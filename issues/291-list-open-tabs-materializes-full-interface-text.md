# [P2] ctx.list_open_tabs() copies every tab's full interface_text on every execute; 30 of 32 callers discard it

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:240-267` — `AppHandlerContext.list_open_tabs()` builds one dict per tab including `"interface_text": rec.interface_text or ""` at `:261`
  - `core/app/app_manager.py:772-777` — `list_open_apps()` is `SELECT * FROM agent_open_apps` (all columns, including the full stored render)
  - Discarding callers (read only `app_id` / `tab_label` / `params`): `apps/answer/handler.py:804-838`, `apps/claim_audit/handler.py:119-131`, `apps/generality_audit/handler.py:671-683`, `apps/search_pool/handler.py:253-268`, `apps/handoff_card/handler.py:112-139` — and 27 more handlers; `grep -rln list_open_tabs apps/` returns 32 files
  - Only two consumers touch the field: `apps/context_audit/handler.py:108` (uses `len()` only), `apps/stage_digest/handler.py:88` (immediately caps to 400 chars)
  - Contrast: open #269 is the per-tab `SELECT` inside `refresh_interface()` on the context-rebuild path; open #270 is duplication of the "read my own tab state" helper. Neither changes this accessor's field selection.

## Problem

The sanctioned "read my own tab state" accessor returns strictly more data than
any app can use. Every call materializes the entire stored interface render of
every open tab into a new dict, then the caller throws it away:

```python
# core/app/app_manager.py:251-266
records = self._app_tab_mgr.list_open_apps(agent_id)   # SELECT * — all columns
if max_tabs is not None:
    records = records[:max_tabs]
return [
    {
        "id": rec.id or "",
        "agent_id": rec.agent_id or "",
        "app_id": rec.app_id or "",
        "tab_label": rec.tab_label or "",
        "params": rec.params or "",
        "interface_text": rec.interface_text or "",   # full render, copied
        ...
    }
    for rec in records
]
```

For a typical 40-tab world with 1–10 KB of stored interface text per tab, that
is ~40 KB–400 KB of string references assembled and discarded on **every**
`execute()` of 30+ apps. `handoff_card` normalizes the row down to three fields
(`apps/handoff_card/handler.py:118-139`); `answer`, `claim_audit`,
`generality_audit` and `search_pool` do the same. The two apps that do read it
need only `len(itext)` (`context_audit:108-114`) or a 400-char slice
(`stage_digest:88`), so even they do not need the full body handed to them.

The cost is pure allocation on an app-execute path — no behavior depends on the
extra field. Tab count is already unbounded (open #259), so the waste scales
with the agent's accumulated tab world.

## Why it matters (vision link)

`VISION.md:24-25` — the context is rebuilt every turn, so wasted work in the hot
path is paid on EVERY turn, and "bloat is the enemy." `VISION.md:27` asks for a
"Lean and fast" harness and `VISION.md:33` names duplicate/unbounded work as a
first-class audit lens. This is a constant-per-tab copy on the most frequently
exercised accessor in the app API, strictly redundant with the data the callers
already discard.

## Suggested fix

Core-local, one session (fix dept owns `core/`), no app-to-app imports:

1. Add `include_interface: bool = False` to `AppHandlerContext.list_open_tabs`
   (`app_manager.py:240`). When false, omit `"interface_text"` from each dict;
   optionally return `"interface_chars": len(rec.interface_text or "")` so
   length-only consumers stay cheap. Keep the true path byte-identical for
   backward compatibility.
2. No caller changes needed for the 30 discarding apps. Switch
   `apps/stage_digest/handler.py:88` to the capped/bounded field and
   `apps/context_audit/handler.py:108-114` to `interface_chars` so neither
   materializes the full body (this also removes their need to opt in).
3. Observe, don't assert: open several tabs with large interfaces in
   `python -m cli_service.server -s`, then execute `answer`, `handoff_card`,
   `stage_digest` and `context_audit` and READ the rebuilt context. Tab state
   round-trips, digest previews and audit `chars` values must be unchanged;
   only the discarded copies disappear. Run `tests/sim_observe.py` and read the
   full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
