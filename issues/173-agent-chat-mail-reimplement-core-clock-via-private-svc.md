# [P2] `agent_chat` and `agent_mail` reimplement `TimeService.now()` via private core `_svc` raw SQL (follow-up to #134)

- Status: done
- Area: vision
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24)
- App/core paths:
  - `apps/agent_chat/handler.py:41-43` (`_get_svc` via private `ctx._agent_app_mgr._svc`)
  - `apps/agent_chat/handler.py:63-75` (`_agent_now` mirrors `TimeService.now()` from `time_config`)
  - `apps/agent_chat/handler.py:78-90` (private `app_agent_chat` table), `:189` (`_agent_now` timestamp bind)
  - `apps/agent_mail/handler.py:39-41` (private `_svc`)
  - `apps/agent_mail/handler.py:61-75` (`_agent_now` mirror), `:240,259,270` (private `app_agent_mail` table + timestamp binds)
  - `core/time/time_service.py` (authoritative clock), `core/app/app_manager.py:113-127` (`AppHandlerContext` exposes only `get_app_config`)

## Problem

Two more apps reach into the frozen core's private DB handle and duplicate the
authoritative agent clock:

```python
# apps/agent_chat/handler.py:63-66 (agent_mail:61-64 is byte-identical in shape)
def _agent_now(svc) -> datetime.datetime:
    """Mirror TimeService.now() from time_config (no core import)."""
    cfg = {r["key"]: r["value"] for r in svc.query("SELECT key, value FROM time_config")}
    ...
```

```python
# apps/agent_chat/handler.py:41-43
def _get_svc(ctx):
    mgr = getattr(ctx, "_agent_app_mgr", None)
    return getattr(mgr, "_svc", None) if mgr is not None else None
```

Both apps hard-code `time_config` keys (`real_epoch`, `agent_epoch`, `ratio`)
and re-derive `agent_epoch + (real_now - real_epoch) * ratio` with their own
`ratio <= 0` fallback. Any change to `core/time/time_service.py` silently
desyncs the timestamps stamped on chat messages and mail. Both also keep
canonical message state in private `app_agent_chat` / `app_agent_mail` tables
outside the tab model — a human driving `python -m cli_service.server -s`
sees that state only via the app's own execute-result snapshot, never through
an authoritative tab.

This is a **follow-up, not a duplicate**: open #134 names only `notify` and
`memory_search`, #133 only `cron_job`, #123 only `reminder`, and #143/#163 file
raw SQL on `agent_open_apps` (tab state), not these two apps or `time_config`.
Neither `agent_chat` nor `agent_mail` is named in any open issue. The five
apps that mirror the clock are now `cron_job`, `notify`, `reminder`,
`agent_chat`, `agent_mail` (#134 counts two of them) — the shared fix must
cover this pair too or the drift persists.

## Why it matters (vision link)

VISION.md:12-15 "Growth is extension-only … `core/` … frozen" and
VISION.md:35-36 + agent.md harness-diff rule 6 — logic duplicated out of core
through a private handle, with authoritative state in private tables a human
cannot observe via the simulator. These apps cannot function without frozen
core internals, so they are extension-only only on paper.

## Suggested fix

Core change unavoidable for a clean fix (same conclusion as #134/#143): give
`AppHandlerContext` a controlled agent-clock accessor (e.g. `agent_now()`)
delegating to `TimeService.now()`, plus a controlled accessor for the apps'
message state, then delete `_get_svc` + the local `_agent_now` mirrors in
`agent_chat` and `agent_mail` and stamp timestamps from the accessor. Gate
owns `core/`; builders may only edit their own app dirs. Keep each app's
result shape and message schema unchanged so existing tabs still render.
In the same pass, register a request in `proposals/_lib-requests.md` for a
shared `apps._lib.schedule.agent_now` helper (do not edit `apps/_lib/`).
Observe in the simulator that a chat send and a mail send/reply stamp the
same agent time as the canonical `__time__` tab, with no private `_svc` access.

## Builder notes

Fixed on `build/test` (commit subject: `fix: 173-agent-chat-mail-reimplement-core-clock-via-private-svc`). No core or `sim_agent_service/` edit was needed: `AppHandlerContext` already exposes the two controlled accessors this issue asks for — `agent_now()` (delegating to the authoritative `TimeService`, issue #123) and `app_store()` (agent+app-scoped record store, issues #133/#134). The auditor's "core change unavoidable" precondition is therefore already satisfied on this tree.

- Deleted `_get_svc`, the local `_agent_now` mirrors and every hardcoded `time_config` / `app_agent_chat` / `app_agent_mail` SQL statement from both handlers. `agent_chat.send`, `agent_mail.send`/`reply`/`read`/`ack` now stamp timestamps from `ctx.agent_now()` (UTC fallback preserved). Message state now lives in `ctx.app_store("__shared__", <app_id>)`; recipient/sender filtering, ordering, id-cursor polling, inbox caps, thread-participation checks and pruning are done in the handler against the trusted `agent_id`, exactly reproducing the old single-table semantics. All result shapes, message schemas, ops and `past_action_summary` strings are unchanged; no `apps/_lib/`, core, README, BATCH-QUEUE or queues edit.
- Filed `## REQUEST: apps/_lib/schedule.py — agent_now clock helper (issue #173)` in `proposals/_lib-requests.md` (gate owns `_lib/`), so the shared clock helper can be landed later; no local `_lib` stand-in was needed because the controlled core accessor is authoritative.

Observed both paths directly: with the agent epoch shifted to `2035-01-01T00:00:00+00:00`, sent chat/mail records carry `created_at=2035-01-01T00:00:00+00:00` — the authoritative agent clock, not wall time. `python3 tests/sim_observe.py` exits 0 (full output read; agent_mail send/inbox/read/ack/sent and agent_chat send/poll/reply/bad-recipient lines match baseline semantics modulo random ids). `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` → 21 passed, no new failures. `tests/test_apps_agent_chat.py` + `tests/test_apps_agent_mail.py` → 6 passed.
