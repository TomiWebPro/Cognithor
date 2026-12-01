# [P2] Per-agent app install / enable / disable / config are REST-only world mutations with no cause line or replayable command

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `api_service/routers/apps_router.py:174-202` (`install_app`), `:218-228` (`uninstall_app`), `:231-241` (`enable_app`), `:244-254` (`disable_app`), `:257-271` (`set_app_config`)
  - `core/agent/runner.py:835-855` and `sim_agent_service/simulator.py:616-634` — both dispatch paths gate on `record.is_enabled` and inject `action["_app_config"] = json.loads(record.config)` on **every** `execute`
  - `core/app/list_apps.py:30-33,42-63` — the only tab reflection is the *effect* (enabled app ids/names/descriptions); neither config values nor the install/enable transition is rendered
  - `grep -rn "record_action" api_service/ --include=*.py` returns zero — no past action is emitted by any of these routes
  - `grep -rnE "install_app|enable_app|disable_app|uninstall_app|set_app_config" sim_agent_service/ core/agent/ --include=*.py` returns zero — no brace command exists in either dispatch path

## Problem

An authenticated operator can reshape an agent's entire capability set through REST with no representation in the agent's tab world:

```python
# api_service/routers/apps_router.py:257-271
config = payload.get("config")
config_json = json.dumps(config) if config is not None and not isinstance(config, str) else config
record = agent_app_mgr.set_app_config(agent_id, app_id, config_json)
```

The same is true for `install_app` (`:192-196`), `uninstall_app` (`:225`), `enable_app` (`:238`) and `disable_app` (`:251`). These transitions change what the agent can do: apps appear/disappear from `__list_apps__`, `execute` starts being allowed or refused (`runner.py:835-849`, `simulator.py:617-628`), and the stored config shapes **every** subsequent execute (`_app_config` at `runner.py:853`, `simulator.py:632`) — including, with the in-flight terminal hardening, whether the shell is jailed or unrestricted. Yet none of these routes calls `record_action`, and neither `AgentRunner` nor `simulator._dispatch` has a command for install/enable/disable/config. A human driving `python -m cli_service.server -s` sees a world that changed (apps and behavior differ) but with no cause line in `__past_actions__` and no command they could have issued to reproduce it.

Not already filed: #332 names only `PATCH /tabs/{tab_id}/persist` / `set_tab_persistence`; #320 explicitly scopes itself to `notes_router`/`diary_router`/`alarms_router`; #334 and #335 cover time config and agent status respectively. #252/#255 cite these same `apps_router` routes but only for secret-echo leaks (security, not observability), and #477 is the dead `get_config_schema()` discovery hook. No open issue frames per-agent app install/enable/disable/config as an unobservable world mutation.

## Why it matters (vision link)

`VISION.md:22-23` — "a human must always be able to step into the agent's shoes." `VISION.md:35-36` — "vision breaks: anything a human can't observe via the simulator" is the auditor's lens. The agent's world is rebuilt from tabs every turn (`VISION.md:4-5`); an external mutation that changes which apps exist and how they behave, with no cause line and no replayable command, makes the human's observed world incomplete and unreproducible.

## Suggested fix

Frozen-`api_service` exception (as used by #310/#319/#320/#332), one session:

1. Emit one compact, bounded past-action row per successful mutation via the shared writer (`app.state.past_actions_svc`), mirroring the payload shape at `core/agent/runner.py:260-272` — record only `app_id` and the transition (e.g. `installed`/`enabled`/`config_set`), never the rendered interface or full config body.
2. Add replayable `install_app` / `enable_app` / `disable_app` / `uninstall_app` / `set_app_config` commands to both `AgentRunner` and `simulator._dispatch` (mirroring the `open_app` result shape), or route the REST calls through the same shared writer both dispatch paths use so they cannot drift again.
3. Verify by observation: flip an app's config via REST, open the simulator, read `__list_apps__`, `__past_actions__` and a subsequent `execute` in the rebuilt context, and confirm one cause line explains the change and the same command reproduces it. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

