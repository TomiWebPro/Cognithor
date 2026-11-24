# [P1] Simulator strips leading `/` from command names; runner does not

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/agent/runner.py:210` — `command = normalize_command(str(cmd_obj.get("command", "")).lower())` (no `.lstrip("/")`); recognized set at `:185-191`
  - `sim_agent_service/simulator.py:402-403` — `command = item.get("command", "").lower().lstrip("/")` **then** `normalize_command(command)`
  - `core/agent/command_input.py:75-77` — `normalize_command` only maps `open_app`/`close_tab`

## Problem

The structured-input path of the simulator normalizes away a leading slash on the `command` field; the runner does not:

```
input command "/wait"
  runner:    normalize_command("/wait".lower())              -> "/wait"  (not recognized)
  simulator: normalize_command("/wait".lower().lstrip("/"))  -> "wait"   (executed)
```

So `{"command":"/wait","duration":5}` drives a real wait + past-action in the simulator, but in production the JSON block is left verbatim in the response text and no wait occurs. Same for `/execute`, `/config`, `/set_alarm`, etc. This is a distinct normalization from the three in #101 (`fix_json_keys`, `normalize_item`, `normalize_command`); `.lstrip("/")` was never moved into the shared helper.

## Why it matters (vision link)

`agent.md:39-43` — "`_dispatch` must always accept exactly what production `AgentRunner` accepts … treat that as a P0 bug"; VISION.md:32 "Drift: simulator vs production `AgentRunner` accepting different things." A human can drive slash-prefixed commands in the simulator that do nothing in production, breaking step-in observability.

## Suggested fix

Unify in the shared helper: move `.lstrip("/")` into `core/agent/command_input.py::normalize_command` so both `simulator.py:402-403` and `runner.py:210` inherit it, then drop the simulator-local `.lstrip("/")`. Add a `{"command":"/wait",...}` probe to the protocol-loop step in `tests/sim_observe.py` and confirm both paths execute it.

## Builder notes

Fixed by taking the issue's "unify in the shared helper" option, but scoped so
no `apps/_lib/` edit is needed (gate owns it) — the shared helper here is the
core command-input normalizer both dispatch paths already import, so no
`proposals/_lib-requests.md` entry applies.

- `core/agent/command_input.py` — `normalize_command` now strips a leading `/`
  (`command.lstrip("/")`) before applying the `open_app`/`close_tab` aliases.
  Added this as normalization #4 in the module docstring. Both the production
  runner and the simulator funnel through this helper, so a model-supplied
  `"/wait"` / `"/execute"` / `"/set_alarm"` is recognized identically on both
  paths and the accepted command set cannot re-diverge.
- `sim_agent_service/simulator.py` — dropped the simulator-local
  `.lstrip("/")` from the structured-input `command` assignment (kept the
  defensive `str()` coercion from #126); the shell/embedded paths inherit the
  shared behavior through the same `normalize_command` call.

Observed: `tests/test_core_parity.py::test_leading_slash_command_executes_in_both_paths`
went from XFAIL to XPASS — both paths now execute `{"command":"/wait","duration":0.25}`
and leave the same observable state (one past action). Marker left for the
batch closeout that converts xfail parity cases to real guards (same pattern
as the #102 test-only closeout commit already on this branch).

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures. No `apps/_lib/`, README, BATCH-QUEUE or queue edits.

Commit: `fix: 110-simulator-strips-leading-slash-command-names`

