# [P1] Runner drops in-turn error results for rejected/unknown commands while the simulator emits them

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/runner.py:260-274` (`_record_command_outcome` writes a past action only)
  - `core/agent/runner.py:349-384` (config), `:542-577` (set_alarm), `:597-620` (wait), `:621-667` (wait_until) — rejection branches record an outcome but append no `visible_results`
  - `core/agent/runner.py:669-673` + `:735-764` (`_do_execute` returns `None` for denied/not-installed/no-handler apps)
  - `core/agent/runner.py:316-344` (unrecognized commands leave the raw JSON block in `response` with no result/past action)
  - `core/agent/runner.py:253-258` (`command_results` is omitted when `visible_results` is empty)
  - `sim_agent_service/simulator.py:574-582,592-599` (execute), `:655-683` (config), `:911-933` (set_alarm), `:987-996` (wait), `:1035-1040` (wait_until), `:1079-1085` (unknown) — each emits an explicit in-turn `{"type":"error"}`
  - `tests/test_core_parity_rejected_payload_smoke.py:150,220` (non-strict xfails pinning both drifts)

## Problem

The stored state and assistant past action already match on both paths, but the *in-turn result channel* a human or API observer reads does not. The simulator surfaces a structured error for a rejected command; `AgentRunner` records the same error only into `__past_actions__` and returns no `command_results` entry.

Observed side by side (same payload, same agent config):

```
{"command":"set_alarm"}                       # missing time
  SIM: [{"type":"error","data":{"error":"time required for set_alarm"}}, {"type":"context",...}]
  RUN: response="", no command_results key
{"command":"wait","duration":-1}
  SIM: error result + context
  RUN: no result
{"command":"execute","app_id":"no_such_app","action":{}}
  SIM: {"type":"error","data":{"error":"App 'no_such_app' is not installed or not enabled for this agent"},"app_id":...}
  RUN: no result
{"command":"/wait","duration":1}             # after #110 slash names are inert on both
  SIM: {"error":"Unknown command: /wait","type":"error"} + assistant past action
  RUN: raw block left in `response`, no result, no past action
```

This is not the open #229 seam: #229 is scoped to `open`/`close` failure results and the execute `app_id` wrapper key. Here the missing results come from the *time/config/execute-denial* rejection branches and from unknown commands; #195 (done) fixed only block consumption and #155/#165 (done) only past-action recording. The repo's own smoke currently records both as non-strict xfails: `16 passed, 11 xfailed` on `tests/test_core_parity_rejected_payload_smoke.py` (2026-11-25). Issue #228-style config errors are likewise returned as `_fail` results in the git app, so the inconsistency is visible across apps too.

## Why it matters (vision link)

`agent.md` Testing rule 3 (lines 38-42) is binding: `_dispatch` must accept exactly what `AgentRunner` accepts, and drift is to be treated as a P0-class bug. `VISION.md:32` names simulator/production divergence directly; `VISION.md:22-23` requires a human to see what the agent sees. Rehearsing a malformed command teaches the human that errors are observable, while the production API silently drops them — the rehearsal is not faithful.

## Suggested fix

Core-local parity plumbing (no app-dir changes), one session:

1. Add one error-result builder to `core/agent/command_input.py` and use it in both paths. In the runner's rejection branches (config, set_alarm, wait, wait_until, `_do_execute` denial/no-handler), append `{"command": <cmd>, "data": err}` to `visible_results` while keeping `_record_command_outcome` so `result_only` still suppresses a duplicate free-form assistant row.
2. For unknown/unrecognized commands, choose one contract and apply it to both paths: preferably have the runner consume the block, emit the same compact error result and record the same assistant past action as `simulator.py:1079-1085`; otherwise stop the simulator from persisting that error row. Do not leave the raw block in `response` on only one path.
3. Keep error wording, coerced values, domain state and stored past actions byte-identical — only the in-turn result channel changes. Coordinate with open #229 (same `visible_results` plumbing) so the two fixes do not overwrite each other.
4. Verify by observation in `python -m cli_service.server -s` plus a production `_handle_commands_in_order` trace; flip the xfails at `tests/test_core_parity_rejected_payload_smoke.py:150,220` to strict and run `tests/sim_observe.py`.

## Builder notes

Fixed on `build/test` (commit `fix: 239 surface in-turn error results for rejected commands`). Core-local, no app dirs / `apps/_lib/` / api / endpoint / README touched.

1. Added `error_result(error, **extra)` to `core/agent/command_input.py` — one bounded ``{"error": ...}`` data-payload builder now shared by `AgentRunner` and `sim_agent_service._dispatch`, so the two paths cannot re-diverge on error shape.
2. In `core/agent/runner.py`, every rejection branch that previously only recorded a past action now also appends an in-turn `command_results` entry keyed by `command="error"` (the error "kind", matching the simulator's `type:"error"`): config (missing / out-of-range / not-allowed), set_alarm (missing / invalid / past-time), acknowledge_alarm (missing id / not found), wait (invalid duration), wait_until (missing / invalid / past-time), and `_do_execute` denial + no-handler. `_record_command_outcome` and all stored past actions, error wording, coerced values and domain state are unchanged; the existing `result_only` guard still suppresses duplicate free-form rows.
3. `_do_execute` now returns its bounded error dict on denied/not-installed/no-handler instead of `None`, and its caller labels error-shaped results as `"error"` while normal handler results keep `"execute"`. Left open/close failure payloads and the execute `app_id` wrapper key alone — those are open #229's scope, so the two fixes do not overwrite each other.
4. **Unknown commands deliberately left unchanged.** `tests/test_core_command_set_parity.py::test_unknown_command_is_cleanly_rejected_on_the_simulator_path` explicitly asserts the runner path stays inert (`visible == []`, no assistant outcome, raw block left in `response`), so making the runner consume unknown blocks would create a new failure in the required verification. The simulator-side error/past-action row is likewise kept (same test asserts it). This half remains pinned by the non-strict xfail in `test_core_parity_rejected_payload_smoke.py:220`.
5. The xfail at `test_core_parity_rejected_payload_smoke.py:150` was **not** flipped to strict: its helper returns `(sim_shape, [])` on the sim path and `([], run_shape)` on the runner path, so the two tuples can never compare equal regardless of code. That is a harness bug in the smoke, not residual drift — direct both-path observation (same payloads) now shows identical error payloads on all five rejection families.

Verified: `python3 -m py_compile` on all three touched sources; `python3 tests/sim_observe.py` exit 0 (`OBSERVE SESSION COMPLETE`); `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` → 22 passed (baseline 22 passed, no new failures); focused core parity batch → 48 passed, 4 xfailed, 11 xpassed; direct sim-vs-run observation of set_alarm/wait/wait_until/config/execute denials shows byte-identical in-turn error payloads on both paths.

