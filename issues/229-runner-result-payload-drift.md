# [P1] Runner `command_results` still drift from simulator result payloads (open/close errors, execute `app_id`)

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/runner.py:669-683` (`visible_results.append` for execute/open/close)
  - `core/agent/runner.py:861-869` (open `ValueError` -> `None`), `:873-881` (close without `tab_id` -> `None`), `:894-902` (close not found -> `None`), `:903-911` (close `ValueError` -> `None`)
  - `sim_agent_service/simulator.py:247-249,259-260` (`_handle_open` error dicts), `:265-266,272,274` (`_handle_close` error dicts)
  - `sim_agent_service/simulator.py:500-518` (truthy result -> `{"type":"result"}` + context refresh)
  - `sim_agent_service/simulator.py:617,625` (execute result carries a top-level `app_id`)

## Problem

Issue #180 wired `visible_results` in `AgentRunner` to mirror the simulator's
`{"type":"result"}` payloads, but its builder note classified open/close
failures as `{"type":"error"}` branches and made the runner return `None` for
them. That classification is wrong: the simulator's handlers return a *truthy*
`{"error": ...}` dict, which the dispatch loop emits as a normal result:

```python
# sim_agent_service/simulator.py:247-249,500-503
if app is None and not (app_id and app_id.startswith("__")):
    return {"error": f"App '{app_id}' not found"}
...
result = _handle_open(item, services, agent_id)
if result:
    results.append({"type": "result", "command": "open", "data": result})
    results.append({"type": "context", "content": _ctx()})
```

The runner discards the identical failures:

```python
# core/agent/runner.py:861-869,674-678
except ValueError as e:
    ...
    return None            # -> no visible_results.append -> no command_results
...
result_data = self._do_open_app(cmd_obj, agent_id)
if result_data is not None:
    visible_results.append({"command": "open", "data": result_data})
```

Observed side by side on the same turn:

```
{"command":"open","app_id":"no_such_app"}
  SIM: [{"type":"result","command":"open",
         "data":{"error":"App 'no_such_app' not found"}}, {"type":"context",...}]
  RUN: response="", command_results=[]          # failure reason never surfaces

{"command":"close","tab_id":"nope"}
  SIM: [{"type":"result","command":"close",
         "data":{"error":"Tab 'nope' not found"}}, {"type":"context",...}]
  RUN: command_results=[]
```

Both paths do record an assistant past action, so this is specifically the
**in-turn result channel** a human/API observer reads. A second residual from
the same #180 plumbing: the simulator's execute result includes a top-level
`app_id` (`simulator.py:617,625`), while the runner appends only
`{"command": "execute", "data": result_data}` (`runner.py:669-672`), so a
production observer cannot attribute an execute result to its app from
`command_results` alone.

## Why it matters (vision link)

`agent.md` Testing rule 3 (lines 38-42) makes the simulator the contract:
`_dispatch` must accept exactly what `AgentRunner` accepts, and drift is a P0-
class bug. `VISION.md:32` names simulator/production divergence directly;
`VISION.md:22-23` requires a human to see what the agent sees. Here the same
rejected command produces an observable error in rehearsal and silence in
production, so the rehearsal is not faithful.

## Why not a duplicate

#180 is done and its own builder note is the source of the wrong
`{"type":"error"}` classification. #178 concerns `summary=` on *stored* past
actions, #040/#021 concern whether a past action exists at all, #207 concerns a
null/non-string `app_id` crash, and #063/#074 concern diary-only result
surfacing. None of the 41 currently open issues covers the in-turn result
shape of open/close failures or the execute `app_id` wrapper key.

## Suggested fix

Core-local parity plumbing (no app-dir changes), one session:

1. In `core/agent/runner.py`, have `_do_open_app` / `_do_close_tab` return the
   bounded `{"error": ...}` dict on their failure branches instead of `None`,
   so the existing `visible_results.append` sites emit a result matching the
   simulator's `data`. Keep the past-action recording unchanged.
2. Add the top-level `app_id` to the runner's execute result payload to match
   `simulator.py:617,625` (use `cmd_obj`'s `app_id`).
3. Prefer defining these result payloads once in `core/agent/command_input.py`
   and consuming them in both paths, as #180 did for note results, so a future
   addition cannot re-diverge silently.
4. Verify by observation in `python -m cli_service.server -s` and a production
   trace: `open` an unknown app, `close` a missing tab, and execute an app —
   `command_results` / `results` must be byte-shape identical in both paths.
   Run `tests/test_core_command_set_parity.py` and `tests/sim_observe.py`.

## Builder notes

Fix-dept run on `build/test` (synced with `origin/main`: "Already up to date",
no conflict). The 13 issues listed as candidates in the run prompt (015, 023,
030, 046, 051, 053, 056, 059, 061, 065, 086, 090, 096) were all already
`done` from prior loop runs, so I took the lowest-numbered still-open P1
drift/bloat issue instead (#229). Did not touch any dept-owned app dir
(the other open P1 bloat issue, #235, is net's `feed_reader`, whose lane is
actively building), `apps/_lib/`, README.md, BATCH-QUEUE.md or `queues/`.

What changed (core-local parity plumbing, no app-dir changes):
- `core/agent/command_input.py`: added one shared source of truth for the
  in-turn payloads — `app_not_found_error(app_id)`, `open_result(...)`,
  `close_result(...)` and `command_result(command, data, app_id=None)` —
  alongside the existing `error_result`/`note_result` helpers (suggested fix
  step 3). The simulator adds only its own `type` key around `command_result`.
- `core/agent/runner.py`: `_do_open_app` / `_do_close_tab` now return the
  bounded `{"error": ...}` dict on every failure branch instead of `None`,
  so the existing `visible_results.append` sites surface those failures in
  `command_results`, matching the simulator's truthy-error result entry.
  The unknown-app ValueError message is normalized through the shared helper
  so rehearsal and production report the identical payload. `execute`
  results now carry a top-level `app_id` from `cmd_obj` (normal/error labels
  alike), matching `simulator.py`'s result entries. Past-action recording is
  unchanged; no duplicate assistant rows were introduced.
- `sim_agent_service/simulator.py`: `_handle_open` / `_handle_close` and the
  open/close/execute dispatch appends now build their payloads through the
  same shared helpers, so future additions cannot re-diverge silently.

Verification (observe, don't assert):
- Direct side-by-side observation of in-turn entries for `open` with an
  unknown app, `close` with a missing tab, and `execute` on `list_directory`:
  simulator and runner payloads are now identical in all three cases
  (previously open/close produced `command_results=[]` in production and
  execute lacked the top-level `app_id`).
- `python3 tests/sim_observe.py` → EXIT=0; read key lines including
  `### open list_directory -> opened tab=...`, `### execute -> success=True
  entries=[...]`, labeled-tab `tab_in_context=True`,
  `### write->read roundtrip: ... read_back='written by agent'`,
  `### fetch_url: open=opened success=False`, 551 `###` sections and
  `OBSERVE SESSION COMPLETE` — no handler exceptions or sim/runner drift.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed
  (baseline: 3 passed), no new failures.
- Related parity suites: `tests/test_core_command_set_parity.py`,
  `tests/test_core_parity_result_shape_hardening_smoke.py`,
  `tests/test_core_parity_command_results_smoke.py`,
  `tests/test_core_parity_input_fallback_smoke.py` → 26 passed, 2 xfailed,
  4 xpassed — no regressions.

Code fix commit: `702577bcedb643060a889920b5434734dc7ed941` —
`fix: 229-runner-result-payload-drift` (this status flip is the follow-up
closeout commit).

