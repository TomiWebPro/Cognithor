# [P0] Runner command parsing is key-order-sensitive and drifts from simulator JSON acceptance

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:172-195` (`_handle_config_command`)
  - `core/agent/runner.py:205-293` (`_handle_notes_diary_commands` create/edit/reset/delete/write diary patterns)
  - `core/agent/runner.py:323-392` (`_handle_alarm_wait_commands` set_alarm/acknowledge/wait/wait_until patterns)
  - `core/agent/runner.py:394-421` (`_parse_json_block` already exists but not used for most of these)
  - `sim_agent_service/simulator.py:255-274,525-743` (simulator normalizes/parses JSON command objects, key order independent)

## Problem
Production `AgentRunner` extracts many non-app commands from freeform LLM responses using regexes that require a fixed JSON key order and specific formatting, e.g.:

```python
# runner.py:211-213
create_pattern = _re.compile(
    r'\{"command"\s*:\s*"create_note"\s*,\s*"title"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
)
```

```python
# runner.py:329-331
set_alarm_pattern = _re.compile(
    r'\{"command"\s*:\s*"set_alarm"\s*,\s*"time"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"message"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
)
```

Semantically identical valid JSON commands with different key order (e.g. `{"command":"create_note","content":"x","title":"y"}` or `{"command":"edit_note","content":"x","note_id":"n1"}`) or with extra fields interleaved are not matched and therefore silently ignored in production. The simulator dispatch path parses JSON objects (`json.loads`/`_normalize`) so the same command objects are accepted regardless of key order.

`list_diary` in the runner already demonstrates the correct approach by locating the command and parsing the JSON block (`runner.py:294-319`), but other commands do not.

## Why it matters (vision link)
`agent.md` states: "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." and "Tool calls are brace-parsed text..." must keep command JSON exact — but "exact" should mean semantically valid per-command payloads, not a fragile serialized key sequence. Current drift breaks a human's ability to step into the agent's shoes and causes production to drop valid agent commands that work in simulation, harming observability and reliability (VISION areas: drift, waste of turns).

## Suggested fix
Refactor runner command extraction for config/notes/diary/alarm/wait/wait_until to be JSON-structure based like `list_diary`/`_handle_app_commands`: scan for `{"command": ...}` blocks with `_parse_json_block`, `json.loads` them, and dispatch by `command` value and required fields (ignoring key order and tolerating harmless extra keys). Keep the same side effects, logging, and response-stripping behavior. Preserve strict validation where intended (e.g. min/max values, missing required fields) but make acceptance parity with simulator explicit. Manually observe via simulator/scripted run that equivalent payloads with reordered keys behave the same as current canonical forms.

## Builder notes
- Refactored `core/agent/runner.py` `_handle_config_command`, `_handle_notes_diary_commands`, and `_handle_alarm_wait_commands` to scan JSON blocks via `_parse_json_block`/`json.loads` and dispatch by `command`, making acceptance key-order independent and tolerant of harmless extra keys (parity with simulator-style JSON parsing). Preserved side effects, logging, required-field/validation behavior, and response-stripping; `set_alarm` now reads `time_type` from the parsed command object (default `agent`).
- Observed: `python3 tests/sim_observe.py` completed successfully (scripted human-simulation session; observe-as-agent contract). No queue item taken (open P0 issue worked). No commit created in this run.
