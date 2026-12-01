# [P1] Simulator tags invalid-time `set_alarm` error `command="set_alarm"`; runner emits `command="error"` (drift)

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `sim_agent_service/simulator.py:963-964` — the `except (TypeError, ValueError)` branch of the `set_alarm` handler appends `{"type": "error", "command": "set_alarm", "data": err}`. This is the **only** error result in the whole simulator that carries a `command` key: a grep of `"type": "error"` in that file finds ~27 results (`:430, 621, 639, 702, 718, 725, 745, 776, 794, 801, 813, 838, 844, 854, 865, 871, 890, 914, 933, 946, 974, 981, 993, 1006, 1022, 1074`) and every other one is `{"type": "error", "data": ...}` (or `..., "app_id": ...`) with no `command`.
  - `core/agent/runner.py:640-642` — the mirror branch appends `{"command": "error", "data": err}` to `visible_results`, which `run()` returns as `command_results` (`:269-274`).
  - `core/agent/command_input.py:337-352` (`error_result`, the shared *data* builder) and `:384-395` (`command_result`, the label wrapper) — the `data` payload is deliberately shared; only the label argument diverges.
  - `core/time/alarm_service.py:125` — `datetime.datetime.fromisoformat(alarm_time)` is what raises `ValueError` on an unparseable string in both paths.
  - `tests/test_core_parity_rejected_payload_smoke.py` — the rejected-payload parity smoke compares `data` shapes, not the in-turn result label, which is why this survived #239.

## Problem

For the same malformed `set_alarm` command, the two dispatch paths stamp a different `command` label on a byte-identical `data` payload:

```
# sim_agent_service/simulator.py:964  (set_alarm, invalid time)
{"type": "error", "command": "set_alarm", "data": {"error": "Invalid time format: not-a-date"}}

# core/agent/runner.py:642          (set_alarm, invalid time)
{"command": "error", "data": {"error": "Invalid time format: not-a-date"}}
```

A human rehearsing `{"command":"set_alarm","time":"not-a-date"}` in `python -m cli_service.server -s` sees `command: "set_alarm"` on the error result; the production API shows `command: "error"` for the identical command and error string. The persisted assistant past action (`simulator.py:965-966` vs `runner.py:641` via `_record_command_outcome`) and the refreshed context match — only the label differs.

The stray key was introduced by the #172 fix, which added the simulator's bounded `except (TypeError, ValueError)` branch but spelled its label as the command name instead of the error kind. Done #239 then standardized every runner rejection branch to `command="error"` ("the error 'kind', matching the simulator's `type:\"error\"`") and reported byte-identical in-turn error payloads on all five rejection families — but its observation compared `data`, so this single simulator-side label literal was never reconciled. Issue #418 already establishes that a label-only residual like this is fileable independently of #239.

## Why it matters (vision link)

`agent.md` Testing rule 3 (lines 38-42) is binding: `_dispatch` must accept exactly what production `AgentRunner` accepts, and drift is a P0-class break of the human-simulation loop. `VISION.md:32` names simulator-vs-production divergence as a first-class audit lens, and `VISION.md:22-23` requires a human to see exactly what the agent sees. Small local models routinely emit malformed time strings, so this is a reachable path, not a theoretical one. Any consumer keying on `command` (frontend trace rendering, downstream agent logic) cannot treat rehearsal and production traces alike — the same failure reads as a `set_alarm` result in one and an `error` in the other.

## Suggested fix

Core-local, one branch, no app-dir or `apps/_lib/` edit:

1. Delete `"command": "set_alarm"` from `simulator.py:964` so the invalid-time error carries only `{"type": "error", "data": err}`, matching all other simulator error results and the runner's error kind. Prefer `error` as the canonical label for every rejected command on both paths, as done #239's Builder notes established.
2. Do **not** change `runner.py:642` to `"set_alarm"` — that would make the runner inconsistent with its own ten other rejection branches that #239 just unified. Keep error wording, coerced values, domain state and stored past actions byte-identical; only this label changes.
3. Add a parity observation for a malformed non-empty time string (e.g. `"not-a-date"`) to `tests/test_core_parity_rejected_payload_smoke.py` that compares the *label* as well as `data`, then run `python3 tests/sim_observe.py` and read the full output per Testing rule 1. Do not flip the existing non-strict xfail at that file's rejected-command case (it is a harness-shape artifact documented in #239's Builder notes).
4. Do not edit `issues/239`'s or `issues/172`'s status or Builder notes — both are done; this is a residual gap they left behind.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.
