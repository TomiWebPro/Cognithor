# [P1] Runner omits structured past-action records for config/alarm/wait commands (simulator records them)

- Status: open
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/agent/runner.py:186-221` (`_handle_config_command`: updates agent and strips command but never records assistant past action)
  - `core/agent/runner.py:344-423` (`_handle_alarm_wait_commands`: handles `set_alarm`, `acknowledge_alarm`, `wait`, `wait_until`; logs/sets wait state and strips commands but never records assistant past action)
  - `sim_agent_service/simulator.py` dispatch: records structured assistant results/errors for `config` (~`_dispatch` config branch), `set_alarm`/`acknowledge_alarm`/`wait`/`wait_until` (see result payload construction and `past_actions_svc.record_action(...)` in those branches)
  - `core/past_action/past_actions.py` (past actions rendered in rebuilt context every turn)

## Problem
Production `AgentRunner` consumes several command types from the model response without emitting per-command assistant past-action records, while the simulator emits structured records for the same commands. In runner:

- `_handle_config_command` applies/validates `max_past_actions` changes and strips the config block but does not call `past_actions_svc.record_action(...)`.
- `_handle_alarm_wait_commands` handles `set_alarm`, `acknowledge_alarm`, `wait`, and `wait_until` (including success/error cases such as past alarm time or invalid/past `wait_until`) but does not call `past_actions_svc.record_action(...)`; it only logs and, for waits, populates `wait_seconds` returned by `run()`.

Simulator dispatch records command outcomes (success payloads or errors) as assistant past actions for these commands, making them observable in the `__past_actions__` tab and in scripted/human observation sessions.

`AgentRunner.run()` later records the final stripped assistant response once (`runner.py` run tail), but that aggregate string is not equivalent to simulator's structured per-command result records and may omit/reshape command-specific outcome data.

## Why it matters (vision link)
`agent.md` Testing rules: "The simulator is the contract... a human must always be able to step into the agent's shoes." Past actions are part of the rebuilt world every turn; divergent recording means the same agent commands produce different observable history in simulator vs production, breaking parity and making debugging/simulation untrustworthy. This also interacts with turn-history quality under every-turn context rebuilds (VISION: lean, observable state).

## Suggested fix
Align runner command handling with simulator-observable outcomes for these commands, without introducing duplicate bloat:
1. In `_handle_config_command` and `_handle_alarm_wait_commands` (or via a shared helper), record structured assistant past-action results/errors for `config`, `set_alarm`, `acknowledge_alarm`, `wait`, and `wait_until` matching simulator payload semantics (success/error fields, ids/times/durations as applicable).
2. Keep `wait_seconds` return behavior and command stripping unchanged so scheduling/execution semantics remain correct.
3. Coordinate with `issues/035-runner-double-records-assistant-past-actions-p1.md`: avoid double-recording by ensuring the final aggregate assistant response record in `run()` does not redundantly duplicate these newly recorded command outcomes (e.g. skip/compact final record when it only contains consumed command text or equivalent).
4. Verify by observing equivalent command sequences in `python main.py -s` / scripted simulator path and confirming production runner would emit comparable past-action entries for the same commands.

## Builder notes
(leave empty; builder fills in what it did + commit)
