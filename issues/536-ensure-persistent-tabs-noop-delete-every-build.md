# [P2] `ensure_persistent_tabs` issues an unconditional no-op DELETE on every context rebuild when any system tab is hidden

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `core/app/app_manager.py:830-846` — `hidden` is built from the visibility flags and `DELETE FROM agent_open_apps WHERE agent_id = ? AND app_id IN (...)` runs whenever `hidden` is non-empty, with no check that the rows still exist
  - `core/app/app_manager.py:853-857` — the existing system-tab `SELECT id, app_id, is_persistent, params ...` for active apps runs *after* the DELETE and could be reused to learn which tabs actually exist
  - `core/app/app_manager.py:1137` — `ensure_persistent_tabs(...)` is called on every `get_agent_context()` build
  - `core/agent/runner.py:78,139,224` — production builds the context twice per turn (pre-LLM and post-command), so the DELETE runs twice per turn
  - `sim_agent_service/simulator.py` — `_ctx()` is called after nearly every command (~23 call sites), so a batched dispatch pays the same dead write repeatedly
  - `agents_service/database.py:47` / `sim_agent_service/simulator.py:191,235` — `show_context_window=False` is a common default, so `hidden` is routinely non-empty

## Problem

`hidden` is derived from the four visibility flags. Whenever any flag is off, `to_delete` is non-empty and a write execute fires on **every** context build, even though the first build already removed those rows:

```python
# core/app/app_manager.py:830-846
hidden = set()
if not show_context_window:
    hidden.add("__context_window__")
...
to_delete = [a for a in hidden if a in self._SYSTEM_PERSISTENT_APPS]
if to_delete:
    ph = ",".join("?" for _ in to_delete)
    self._svc.execute(
        f"DELETE FROM agent_open_apps WHERE agent_id = ? AND app_id IN ({ph})",
        [agent_id] + to_delete,
    )
```

With `show_context_window=False` (the simulator default and the migrated-DB default), `to_delete == ['__context_window__']` forever, so each of the two runner builds per turn issues a `DELETE` of zero rows. That is a write transaction taking a write lock on the shared service DB (#461) and emitting WAL churn for **zero state change** — paid on every turn of every agent with that flag off, and many times over in a simulator batch. This is the hottest path in the harness, where VISION.md:24-25 says every wasted operation is paid on every turn.

Not a duplicate: done #020 is scoped strictly to the `needs_update` **UPDATE** loop inside `ensure_persistent_tabs`, and its Builder notes explicitly say "no other unconditional mutation existed in the loop" — it never examined the `to_delete` block at `:840-846`. Open #489 quotes these exact lines but classifies them only as a *vision* gap (a REST flag change is unobservable), not as per-turn redundant I/O. Open #256 (`show_notes=False` still renders note bodies) is a different leak. None of the 313 open issues names this per-build no-op write.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." A dead write on the rebuild path is the DB-side equivalent: pure latency and lock contention with nothing to show for it, on the loop a human relies on when stepping through an agent in the simulator (VISION.md:22-23). agent.md testing rules treat the simulator as the contract, so a fix must keep identical visible tab state.

## Suggested fix

Compare-before-delete, one session, behavior preserved:

1. In `ensure_persistent_tabs`, move/duplicate the system-tab `SELECT` at `:853-857` to cover **all** of `_SYSTEM_PERSISTENT_APPS` (both hidden and active) before any write. Build a set of `app_id`s that actually exist for the agent.
2. Issue the `DELETE` only for hidden apps present in that set. Reuse the same fetched rows for the existing active-tab update loop so this adds no second scan. When none of the hidden tabs exist — the steady state — the DELETE is skipped entirely.
3. Observe (agent.md rule 1), don't assert wording: with `show_context_window=False`, drive several steady-state context rebuilds in `python -m cli_service.server -s` and in a runner turn, trace `DELETE FROM agent_open_apps` calls, and read the output — the count must drop to zero after the first build while the rebuilt context (no `[Context Window]` section) is unchanged. Run `python3 tests/sim_observe.py` and read the full output.
4. Core change is unavoidable: the bug lives in `core/app/app_manager.py`, shared tab-management code with no app-shaped equivalent under the extension-only rule.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

