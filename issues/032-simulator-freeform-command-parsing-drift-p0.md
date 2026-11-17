# [P0] Simulator rejects free-form embedded agent commands that production `AgentRunner` parses

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `sim_agent_service/simulator.py:296-351` (`_dispatch` JSON-only parsing and "Nothing matched" fallback)
  - `core/agent/runner.py:172-213` (`_handle_config_command` brace/JSON-block scan in response text)
  - `core/agent/runner.py:439-467` (`_handle_app_commands` extracts embedded execute/open_app/close_tab blocks)
  - `core/agent/runner.py:223-331,333-409` (note/diary/alarm/wait command extraction from free-form text)
  - `agent.md` (Testing rules: simulator is the contract)

## Problem
Production `AgentRunner` processes agent output as free-form text containing brace-delimited JSON command blocks (it scans/extracts commands such as config, notes/diary, alarms/wait, and app execute/open/close from the response). The simulator `_dispatch` instead requires the entire input to parse as a single JSON object or array (`json.loads` of the cleaned input); when that fails it returns `{"error": "Nothing matched with the available command", ...}` and records the raw input as a user action.

As a result, a human cannot paste or replay the same free-form model response/command text that production would interpret (e.g. text with an embedded `{"command":"execute", ...}` block, or multiple embedded blocks) into the simulator and observe equivalent behavior. The simulator currently models a structured command protocol, not the production brace-parsed text contract.

Issue 001 (done) aligned execute install/enable gating and tab-op funneling but explicitly noted that full command-vocabulary/parsing parity with runner's free-form text extraction remains; this is that remaining parsing contract gap.

## Why it matters (vision link)
VISION.md and `agent.md` state the simulator is the contract: "a human must always be able to step into the agent's shoes" and `_dispatch` must accept exactly what production `AgentRunner` accepts. Parsing drift breaks observability and makes simulator sessions untrustworthy for validating real agent behavior (violates the human-simulation loop).

## Suggested fix
In one session, align simulator input handling with production command extraction semantics (prefer a shared interpreter/helper used by both to avoid future drift):
1. Extend simulator dispatch to detect and extract/execute brace-delimited command blocks from free-form text using the same rules/command set as `AgentRunner` (config, notes/diary, alarm/wait, execute/open_app/close_tab), while preserving current structured JSON-object/array input support for convenience.
2. Ensure extracted commands produce the same state changes, results, past-action recording, and `process_tab_operations` behavior as production for equivalent inputs.
3. Verify by observing in `python main.py -s` / `tests/sim_observe.py` that a pasted free-form string containing an embedded command block is handled (not rejected as "Nothing matched") and yields the same visible outcome as the production path would for that command.

## Builder notes
- Implemented brace-delimited command block extraction in `sim_agent_service/simulator.py`: added `_parse_json_block`, `_extract_embedded_commands` (recognizes `config/create_note/edit_note/reset_note_lifetime/delete_note/write_diary/list_diary/set_alarm/acknowledge_alarm/wait/wait_until/execute/run/open_app/close_tab`), and updated `_dispatch` to accept free-form text containing embedded command blocks when whole-input JSON parsing fails (while preserving structured JSON object/array inputs). Embedded inputs are recorded once as the raw user input and extracted commands execute through the existing command handlers/`process_tab_operations` path.
- Observed: `python3 tests/sim_observe.py` completed successfully (manifests OK, session start context, catalog, open/execute list_directory, write->read, terminal echo, file_watch baseline/diff, edit_file open/execute/context, tabs/close, garbage/unknown handling). Scripted sim observation: free-form `thinking...\n{"command":"execute","app_id":"list_directory","action":{"path":"apps"}}\nthanks` via simulator dispatch returned execute result `success=True` and context showing the command/result (no "Nothing matched"); unmatched free-form text still yields the "Nothing matched" context behavior.
- No queue item taken (open P0 issue existed). No commit created in this run.
