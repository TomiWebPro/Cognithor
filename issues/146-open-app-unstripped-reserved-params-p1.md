# [P1] `open_app` trusts model-supplied `agent_id` / `_app_config` in params — the #107 sanitizer covers only `execute`

- Status: open
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `core/agent/runner.py:867-878` (`_do_open_app` passes `cmd["params"]` verbatim)
  - `core/app/app_manager.py:380-385` (`open_app`: `params_dict.setdefault("agent_id", agent_id)` then persists + renders with those params)
  - `core/agent/runner.py:803-812` (the fixed path: `_do_execute` calls `strip_reserved_action_keys` and assigns trusted values)
  - `core/agent/command_input.py:95-114` (`RESERVED_ACTION_KEYS` / `strip_reserved_action_keys`)
  - `sim_agent_service/simulator.py:179-201` (simulator `open` path — same unsanitized `params`)
  - representative consumers: `apps/answer_draft/handler.py:392-412`, `apps/api_diff/handler.py:79-85` (`_app_config_from` reads `params["_app_config"]` and falls back to `get_app_config(params["agent_id"], …)`)

## Problem
Issue #107 established that model-supplied command dicts are untrusted and fixed only the `execute` path:

```python
# core/agent/runner.py:808-812
action = strip_reserved_action_keys(action)
action["agent_id"] = agent_id          # plain assignment overrides spoofed value

# core/agent/runner.py:867-873 — open path has no such sanitizer
params = cmd.get("params")
tab_id, interface = self.app_tab_mgr.open_app(
    agent_id=agent_id, app_id=app_id, tab_label=tab_label, params=params)
```

`AppTabManager.open_app` then uses `params_dict.setdefault("agent_id", agent_id)` (`core/app/app_manager.py:382`), so a model-supplied `agent_id` or `_app_config` **wins**, is persisted into `agent_open_apps.params`, and is passed to `_generate_interface` at open time (`:385-387`). Many handlers read `params.get("agent_id")` and `params.get("_app_config")` (e.g. `apps/answer_draft/handler.py:392-412`, `apps/api_diff/handler.py:79-85`), where `_app_config_from` falls back to `handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)` — so forged keys steer data scoping at render time. App-emitted `_open_tabs` requests funnel through the same unsanitized `open_app` via `process_tab_operations` (`core/app/app_manager.py:630-644`). The simulator `open` branch shares the flaw, so this is a simulator+runner contract break, not just a production issue.

This is distinct from #107 (execute only), #027 (`tab_id` ownership), #034 (install/enable gating) and #143 (raw-SQL tab reads).

## Why it matters (vision link)
VISION.md: "Safe by default … no secrets in code" and the security audit lens; agent.md rule 3 requires simulator and runner to accept/strip the same inputs. The `execute` trust boundary was hardened but the other half of the open→execute loop was left open, so forged trusted keys can be persisted into tab state a human then observes via the simulator.

## Suggested fix
Apply `strip_reserved_action_keys` to `cmd["params"]` in both `AgentRunner._do_open_app` and the simulator `open` branch (mirroring `_do_execute`), and change `AppTabManager.open_app` to assign trusted `agent_id` / `_app_config` with plain `=` instead of `setdefault`. Fixing `app_manager.py` is a core change (gate owns it); the dispatch-path sanitizer calls are shared with #107's helper. Keep result/tab shapes identical. Observe via `python main.py -s`: open a tab with a forged `{"params":{"agent_id":"other","_app_config":{...}}}` and confirm the persisted/rendered tab uses the acting agent's trusted values.

## Builder notes
(leave empty; builder fills in what it did + commit)
