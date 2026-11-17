# [P0] Simulator `_dispatch` diverges from production `AgentRunner` (execute gate + command parsing)

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `sim_agent_service/simulator.py:296-455,210-211`
  - `core/agent/runner.py:172-494,436-461,463-494`
  - `core/app/app_manager.py:428-445`

## Problem
Production `AgentRunner` extracts commands from free-form model text (regex/JSON scans in `runner.py`) and enforces per-agent app install/enable before executing any app handler (`_do_execute_app` checks `agent_app_mgr.get_agent_app` + `is_enabled`, then injects `_app_config`). It funnels app result tab ops via `AppTabManager.process_tab_operations` and records some past actions (execute/open).  
Simulator (`sim_agent_service/simulator.py`) instead parses structured JSON input in `_dispatch`, **does not** enforce install/enable for `execute` (calls registered handler directly if present), has a broader/different command set and different recording behavior, and only funnels tab ops through `_process_tab_operations` for execute results. This means a human stepping through the simulator can exercise paths (and bypass gates) that do not match runtime, violating the “simulator is the contract”.

Concrete refs:
- Runner execute gate + config injection + tab ops + past action: `core/agent/runner.py:436-461`
- Runner command extraction from response text: `core/agent/runner.py:172-423`
- Simulator structured dispatch + direct handler execute (no install/enable check): `sim_agent_service/simulator.py:296-455`
- Simulator tab ops funnel helper: `sim_agent_service/simulator.py:210-211`

## Why it matters (vision link)
VISION.md says “Every app human-drivable through the simulator…” and “simulator `_dispatch` must always accept exactly what production `AgentRunner` accepts…” (Testing rules / vision). Drift breaks the ability to safely step into the agent’s shoes and makes simulator observations untrustworthy.

## Suggested fix
In one session: make simulator share the same command-execution semantics as runner (or extract a shared `CommandInterpreter` used by both). At minimum (a) route simulator app `execute` through the same install/enable + config injection checks as `AgentRunner._do_execute_app`, (b) document/align supported command vocabulary, and (c) ensure both call `AppTabManager.process_tab_operations` on the same result shapes. Prefer core/shared module over duplicating logic in `sim_agent_service/`; avoid core redesign beyond what’s needed.

## Builder notes
- Updated `sim_agent_service/simulator.py` `execute`/`run` dispatch to mirror `AgentRunner._do_execute`: injects `agent_id`, enforces per-agent install/enable via `agent_app_mgr.get_agent_app` when available (non-`__` apps), injects `_app_config` from stored config, returns explicit error when not installed/enabled or handler missing, then executes handler and funnels results through `_process_tab_operations` (`AppTabManager.process_tab_operations`) with past-action recording as before.
- Observed: `python3 tests/sim_observe.py` full scripted human-simulation session (open/execute/context flows, tabs, close, garbage/unknown handling) completed successfully. Ad-hoc observe: `execute` on `list_directory` without install now returns `{"error": "App 'list_directory' is not installed or not enabled for this agent"}` in simulator context.
- Note: full command-vocabulary/parsing parity with runner's free-form text extraction remains a larger shared-interpreter refactor; this session addressed the minimum P0 gate/config/tab-op drift called out for execute. No queue item taken (open P0/P1 issue existed). No commit created in this run.