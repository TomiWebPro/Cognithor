# [P0] Simulator `execute` omits `tab_label` → `_tab_label` propagation (drift from AgentRunner)

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `sim_agent_service/simulator.py:434-472` (execute branch in `_dispatch`)
  - `core/agent/runner.py:452-461,475-488` (`_do_execute`)
  - `apps/terminal/handler.py:155-172`, `apps/list_directory/handler.py:122-132`, `apps/read_from_file/handler.py:90-100`, `apps/write_to_file/handler.py:71-84`, `apps/edit_file/handler.py:119-134`, `apps/file_search/handler.py:167-182`, `apps/file_watch/handler.py:187-202` (apps key `_update_tabs` off `_tab_label`/`tab_label`)

## Problem
Production and simulator handle `execute`/`run` differently with respect to command-level `tab_label`.

**Production (`core/agent/runner.py:452-461`):**
```py
app_id = cmd.get("app_id", "")
action = cmd.get("action", cmd.get("params", {}))
if not isinstance(action, dict):
    action = {}
action.setdefault("agent_id", agent_id)
tab_label = cmd.get("tab_label")
if tab_label:
    action.setdefault("_tab_label", tab_label)
```
The handler result is then applied via `process_tab_operations` and recorded.

**Simulator (`sim_agent_service/simulator.py:434-439,472-481`):**
```py
app_id = item.get("app_id", "")
action = item.get("action", item.get("params", {}))
if not isinstance(action, dict):
    action = {}
action = dict(action)
action.setdefault("agent_id", agent_id)
# ... no tab_label extraction / no _tab_label injection ...
```

Many app handlers only emit `_update_tabs` when a tab label is present in params (`tab_label = params.get("_tab_label") or params.get("tab_label")`), so a command like `{"command":"execute","app_id":"terminal","tab_label":"main","action":{"command":"echo hi"}}` updates the labeled tab in production but not in the simulator. This makes human-driven simulator sessions diverge from agent behavior for the same protocol message.

## Why it matters (vision link)
`agent.md` Testing rules: “**The simulator is the contract.** `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts, and both must funnel through `AppTabManager.process_tab_operations`. Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug.” This is a semantic drift in execute handling that breaks observability/parity of tab updates.

## Suggested fix
In `sim_agent_service/simulator.py` execute branch (around `434-439`), mirror production:
- Read `tab_label = item.get("tab_label")` (and/or support `action` vs `params` shapes consistently).
- If truthy, `action.setdefault("_tab_label", tab_label)` before calling the handler.

Keep behavior otherwise identical (same gate, same handler invocation, same `process_tab_operations`/past-action recording). Add a quick sim_observe/smoke check: open or create a labeled tab for an app, execute with `tab_label`, and confirm the tab interface reflects the update in simulator.

## Builder notes
- Mirrored production `AgentRunner._do_execute` behavior in `sim_agent_service/simulator.py` execute dispatch: read command-level `tab_label` and inject `action["_tab_label"]` (setdefault) before handler execution so labeled-tab updates work identically in simulator.
- Observed via `python3 tests/sim_observe.py` (smoke run ok) and a direct simulator drive with `terminal` execute using `tab_label` (`{"command":"execute","app_id":"terminal","tab_label":"term","action":{"command":"echo hi"}}` after opening labeled tab) confirming the tab interface updated with command output in context (parity with runner-side `_tab_label` handling).
