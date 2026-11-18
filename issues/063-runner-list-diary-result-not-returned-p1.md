# [P1] Runner consumes `list_diary` without returning entries to the agent (simulator returns them)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #manual)
- App/core paths:
  - `core/agent/runner.py:231-342` (`_handle_notes_diary_commands`: `list_diary` branch builds `result = {"entries": data}` and records a past action, but never injects the result into the stripped response/turn output; `consumed` removes the command block and returns `response` without the listed data)
  - `sim_agent_service/simulator.py:714-738` (`_dispatch`: `list_diary` appends `{"type": "result", "command": "list_diary", "data": result}` to immediate results, records past action, and refreshes context)
  - `agent.md:41-43` (simulator is the contract; human must be able to observe what the agent sees)

## Problem
When the agent emits `{"command":"list_diary", ...}` in its response, production `AgentRunner` and the simulator diverge in observability:

- **Runner** (`core/agent/runner.py:306-341`): collects diary entries, builds `result = {"entries": data}`, records `json.dumps(result)` as an assistant past action (if enabled), marks `consumed=True`, then strips the command JSON from `response` and continues/returns. The listed entries are not appended to `response`, not returned as command output, and not otherwise made visible to the agent in the current turn.
- **Simulator** (`sim_agent_service/simulator.py:714-738`): returns the entries immediately as a command result payload in the dispatch results (`data` contains `{"entries": [...]}`), in addition to recording past action and returning refreshed context.

Consequence: an agent relying on `list_diary` in production cannot observe the requested diary contents in the same turn (it only removed its own command from its response). The same command is observable in the simulator, so humans/agents stepping through `python main.py -s` see different behavior than `AgentRunner.run()`.

## Why it matters (vision link)
`agent.md` (Testing rules): "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts, and both must funnel through `AppTabManager.process_tab_operations`. Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." `VISION.md`: "Every app human-drivable through the simulator (`python main.py -s`): a human must always be able to step into the agent's shoes." Command outcomes that are visible only in one path break parity and observability.

## Suggested fix
Make `list_diary` outcomes agent-observable in runner with parity to simulator, without bloating rebuilt context (one session):

1. In `core/agent/runner.py:_handle_notes_diary_commands`, when handling `list_diary`, preserve/inject a compact, structured result for the agent instead of silently dropping it. For example, replace the consumed command block with a short textual/JSON result marker in `response` (or append a clearly delimited result snippet) containing the same `entries` payload semantics the simulator exposes, while keeping per-entry truncation already applied (`content[:2000]`).
2. Keep past-action recording behavior intentional (coordinate with `issues/042-runner-command-results-missing-past-actions-drift-p1.md` / `035` patterns if needed) so history is not duplicated noisily, but ensure the agent can see the data in-turn.
3. Verify parity by observing the same `{"command":"list_diary"}` sequence in `python main.py -s` (simulator dispatch) and the production runner path: both should surface the returned entries to the agent/human in that turn.

**Inventive optimization (nobody asked for):** define a small shared helper/contract for "command result feedback" used by runner command handlers (`list_diary`, and later other read/query commands) that returns `(new_response, past_action_payload, visible_payload)` so visibility, past-action logging, and truncation policy stay consistent across commands and future parity fixes become one-line changes instead of ad-hoc string surgery.

## Builder notes
Fixed in the ACTIVE unified path `core/agent/runner.py::_handle_commands_in_order`
(the issue's line refs point at the now-dead `_handle_notes_diary_commands`, which
`run()` no longer calls). No dept-owned app dirs touched; no changes to frozen
`core/` interfaces beyond `runner.py` itself.

- `list_diary` now records the compact JSON result as an assistant past action
  WITHOUT `summary="list_diary"`, so the entries actually render in the rebuilt
  `__past_actions__` tab (a summary would hide them behind that literal word).
- The consumed command block is replaced in-turn with a clearly delimited
  `[list_diary result] {"entries": ...}` marker in the returned `response`, and
  `_handle_commands_in_order` now also returns structured `visible_results`
  that `run()` exposes as `result["command_results"]` — the runner analogue of
  the simulator's `{"type":"result","command":"list_diary","data":...}` payload.
  Per-entry `content[:2000]` truncation preserved.
- Added a `result_only` return flag so a turn made solely of injected command
  results does NOT also get a duplicate free-form `"response"` past action
  (issue #035); mixed free-text + command turns still record the free text.
- Added a both-paths parity observation (#063 block) to `tests/sim_observe.py`.

Verified by READING `python3 tests/sim_observe.py` output (exit 0, no crashes):
```
### #063 simulator list_diary: result_payload=True entries_visible=True
### #063 runner list_diary: in_response=True command_results=['list_diary'] entries_visible=True result_only=True new_past_actions=1
```
Both paths surface the entries in-turn; exactly one past action per path (no
duplicate). Commit: `fix: #063 surface list_diary results in runner (simulator parity)`.
