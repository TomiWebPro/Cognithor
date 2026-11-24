# [P2] Falsy-but-present alarm_id produces different error payload in simulator vs runner

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:778-796` — `alarm_id = item.get("alarm_id", "")` at `:778`, truthiness guard `if not alarm_id:` at `:781-783`, recorded payload at `:790-796`
  - `core/agent/runner.py:396-409` — `alarm_id = cmd_obj.get("alarm_id")` at `:397`, `if alarm_id is None:` at `:398-399`, `alarm_id = str(alarm_id)` at `:401`, not-found payload at `:407-408`

## Problem
The two paths use different "missing id" checks, so a falsy-but-present `alarm_id` records a different error in `__past_actions__`:

```python
# simulator.py:778-783
alarm_id = item.get("alarm_id", "")   # default is empty string
if not alarm_id:                       # "" , 0 , False all treated as missing
    err = {"error": "alarm_id required"}
```

```python
# runner.py:397-401
alarm_id = cmd_obj.get("alarm_id")     # default is None
if alarm_id is None:                    # only None treated as missing
    ...
alarm_id = str(alarm_id)                # "" -> "", 0 -> "0"
```

For `{"command":"acknowledge_alarm","alarm_id":""}` the simulator records `{"error": "alarm_id required"}` while the runner calls `acknowledge_alarm("")` and records `{"error": "Alarm '' not found"}`. For `alarm_id: 0` the runner records `{"error": "Alarm '0' not found"}`. Neither input crashes either path, so this is a pure recorded-outcome divergence, not the crash fixed by #080 or the type-coercion crash in #139.

## Why it matters (vision link)
VISION.md:32 "Drift: simulator vs production `AgentRunner` accepting different things" and agent.md Testing rule 3 (the simulator `_dispatch` is the contract). Byte-identical commands must produce identical observable past-action records in both paths.

## Suggested fix
Converge on one normalization: use the same falsy check (`if not alarm_id`) and the same coercion/order in both paths, then emit one canonical error payload. Coordinate the coercion direction with #139 so the two fixes do not fight. Observe empty-string and `0` alarm ids through simulator `_dispatch` and the runner handler against a clean agent and compare the `__past_actions__` tails.

## Builder notes

Closed on build/test. The divergence described here is no longer present:
both paths now use the same normalization (`alarm_id = item.get("alarm_id")` /
`cmd_obj.get("alarm_id")`, `if alarm_id is None`, then `str(alarm_id)`) and the
same canonical error payloads. This convergence landed earlier via #139
(str-coercion) and #145 (owner-scoped "not found" shape); no further code edit
was needed.

Observed through the simulator (`tests/app_check.py` `make_services` +
`dispatch`, fresh temp DB):
- `alarm_id=""`  -> `{"error": "Alarm '' not found"}`
- `alarm_id=0`   -> `{"error": "Alarm '0' not found"}`
- `alarm_id=False` -> `{"error": "Alarm 'False' not found"}`
- `alarm_id=None` -> `{"error": "alarm_id required"}`
with identical strings in `core/agent/runner.py:540-553` (both paths str-coerce
and emit the same "Alarm '<id>' not found" / "alarm_id required" payloads).

Verification: `python3 tests/sim_observe.py` exit 0 and
`python3 -m pytest tests/test_apps_file_search.py -q` 3 passed (no new failures).
Commit: `fix: 156-falsy-alarm-id-error-drift` (issue status/notes only; no core,
`apps/_lib/`, README.md, BATCH-QUEUE.md or queues/ edits).
(leave empty; builder fills in what it did + commit)
