# [P0] Production `AgentRunner` does not handle `list_diary` (simulator-only command drift)

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `sim_agent_service/simulator.py:265,642-659,754`
  - `core/agent/runner.py:132,205-294,296-423`

## Problem
The simulator accepts and executes `{"command":"list_diary", "date":"YYYY-MM-DD"}` as a first-class command (and advertises it in help), returning diary entries from `DiaryService.list_entries(...)`. Production `AgentRunner` has no equivalent handling:

- Simulator shortcut/dispatch/help: `sim_agent_service/simulator.py:265` (`"list_diary"`), `642-659` (executes `diary_svc.list_entries`, records result, appends context), `754` (help entry).
- Runner parses diary-related model output only for `write_diary` via a fixed-order regex inside `_handle_notes_diary_commands` (`core/agent/runner.py:280-294`), and `_handle_app_commands` only processes `execute/run/open_app/close_tab` (`core/agent/runner.py:377-423`). There is no `list_diary` parsing, no diary listing path, and no way for a production agent response containing `list_diary` to produce the same observable result as the simulator.

A human can list diary entries in `python main.py -s`, but the same command issued in production agent text is ignored/not interpreted the same way, so simulator observations do not match runtime behavior.

## Why it matters (vision link)
VISION.md area 2 (Drift): "simulator vs production `AgentRunner` accepting different things." Testing rules (agent.md): "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." and a human must be able to step into the agent's shoes. Unsupported simulator commands break that contract and make diary inspection unobservable/reproducible only in sim.

## Suggested fix
In one session, align diary command handling between simulator and runner (prefer extracting shared command parsing/handling over duplicating regex logic):
1. Add production support for `list_diary` in `core/agent/runner.py` (e.g. detect/parse `{"command":"list_diary", ...}` in the response-command handling path) to call `self.diary_svc.list_entries(agent_id, date=...)` and record a compact assistant past-action/result consistent with simulator semantics.
2. Ensure the command is removed/consumed from the response text like other handled commands so it does not leak as raw text.
3. Keep behavior observable and non-bloating: return/record only necessary fields (date/content/timestamps) and consider truncation if diary content can be large.
4. Verify by observing the same `list_diary` command in `python main.py -s` and via the production runner path (or an equivalent scripted observe harness) produce matching outcomes.

## Builder notes
- Added production `list_diary` handling in `core/agent/runner.py` (`_handle_notes_diary_commands`): detects/parses `{"command":"list_diary", ...}` via `_parse_json_block`, calls `diary_svc.list_entries(agent_id, date=...)`, builds compact `{"entries":[{date,content,created_at,updated_at}]}` with per-entry content truncation (>2000 chars), records assistant past-action `json.dumps(result)` when `past_actions_svc` present, and strips/consumes the command from response text.
- Observed: `python3 tests/sim_observe.py` completed successfully (full scripted human-simulation session). Targeted observe: simulator dispatch `write_diary` then `list_diary` returned expected entry; runner `_handle_notes_diary_commands` consumed `'before {"command":"list_diary"} after'` -> `'before  after'` and recorded `{"entries":[...]}` in past actions (matching observable shape).
- No queue item taken (open P0 issue existed). No commit created in this run. No new/changed app; `list_diary` command drift fixed.
