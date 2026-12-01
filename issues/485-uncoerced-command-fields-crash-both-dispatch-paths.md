# [P1] Uncoerced non-string command fields (`tab_label`, `execute` `app_id`) escape both dispatch paths as uncaught exceptions and kill the turn

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (issue-finder run)
- App/core paths:
  - `core/app/app_manager.py:84-90,662,693` — `_cap_tab_label()` returns non-strings unchanged; `open_app()` binds `tab_label` raw into the `agent_open_apps` INSERT.
  - `core/agent/runner.py:821-823,835,949-950,960-965,976-984` — `execute` reads `app_id` raw and calls `app_id.startswith("__")`; `open` reads `tab_label` raw and passes it to `open_app`. `_do_open_app` catches only `ValueError`, so a SQLite bind error escapes.
  - `sim_agent_service/simulator.py:248-249,266-274,603,617` — same two fields read raw; `_handle_open` catches only `ValueError`, so the bind error escapes `_dispatch`.
  - `core/agent/command_input.py:168-183` — `coerce_app_id()` exists and is used by the `open` path (done #207) but not by `execute`; no coercion helper exists for `tab_label`.

## Problem

The #207 fix hardened `app_id` on the `open`/`open_app` path only. Two sibling
model-controlled fields still reach type-sensitive code uncoerced, and a single
malformed command aborts the entire turn on **both** dispatch paths.

Observed through `tests/app_check.py` (`make_services` + `dispatch`), a fresh
booted stack on temp DBs:

```
=== open tab_label=dict ===
RAISED: ProgrammingError Error binding parameter 4: type 'dict' is not supported
=== open tab_label=list ===
RAISED: ProgrammingError Error binding parameter 4: type 'list' is not supported

=== execute app_id=dict ===
RAISED: AttributeError 'dict' object has no attribute 'startswith'
=== execute app_id=int ===
RAISED: AttributeError 'int' object has no attribute 'startswith'
=== execute app_id=NoneType ===
RAISED: AttributeError 'NoneType' object has no attribute 'startswith'
```

Reproduce with `{"command":"open","app_id":"__notes__","tab_label":{"a":"x"}}`
or `{"command":"execute","app_id":{"a":"x"},"action":{}}`.

Root cause:

- `_cap_tab_label()` (`core/app/app_manager.py:84-90`) explicitly passes
  non-strings through, then `open_app()` binds the value at `:693`. `sqlite3`
  rejects dict/list parameters with `ProgrammingError`. Neither
  `AgentRunner._do_open_app` (`runner.py:976`) nor the simulator's
  `_handle_open` (`simulator.py:273`) catches anything but `ValueError`.
- For `execute`, `app_id.startswith("__")` is called on the raw value in both
  paths (`runner.py:835`, `simulator.py:617`) before any handler lookup, so a
  non-string kills the dispatch with `AttributeError`.

In production, `AgentRunner.run()` catches the exception only to record a
`status="failed"` run row and then **re-raises** it (`runner.py:232-241`) — there
is no bounded error result, no refreshed context and no response. In the
simulator the exception propagates out of `_dispatch`, killing the human's
rehearsal session with no observation at all.

## Why it matters (vision link)

VISION.md:22-23: "Every app human-drivable through the simulator … a human must
always be able to step into the agent's shoes." A malformed command from a
small local model (brace-parsed text, so no schema validation) is routine; here
it destroys the shoes rather than producing an observable rejection. `agent.md:29-33`
requires a bounded, observed outcome, not a session-ending traceback. The
existing `coerce_app_id()` helper shows the intended app-shaped pattern, but it
was applied to one field on one path, leaving the same class of crash live in
two other places — the incomplete-fix counterpart of done #207.

## Suggested fix

One session, app-shaped/core-shared, no new app:

1. Add a shared `coerce_tab_label(value)` to `core/agent/command_input.py`
   beside `coerce_app_id()` (return `""` or `None` for non-strings; cap to
   `_MAX_TAB_LABEL_CHARS`). Call it in `AgentRunner._do_open_app`
   (`runner.py:950`) and the simulator's `_handle_open` (`simulator.py:249`)
   before `open_app`.
2. Reuse `coerce_app_id()` in both `execute` branches (`runner.py:822`,
   `simulator.py:603`) so a non-string `app_id` takes the existing bounded
   "not installed/not enabled" error path instead of `.startswith()`.
3. Verify by observation, not assertion: drive both commands above through
   `tests/sim_observe.py` and the live `_dispatch`; confirm each returns a
   bounded error result plus a refreshed context and the session continues.

Core change is unavoidable only in the sense that `command_input.py` and
`app_manager.py` are the frozen shared choke points; no app-owned directory is
involved.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.
