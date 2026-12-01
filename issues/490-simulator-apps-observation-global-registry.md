# [P2] Simulator `apps` observation advertises the global registry, not the agent's usable app set

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (issue-finder run)
- App/core paths:
  - `sim_agent_service/simulator.py:591-597` — `apps` observation calls `app_registry.list_available_apps()` (global `apps` table)
  - `sim_agent_service/simulator.py:616-621` — `execute` refuses any app without an enabled per-agent record
  - `sim_agent_service/simulator.py:1086` — help text `"List available apps"` (the same label the agent's tab uses)
  - `apps_service/database.py:168-179` (`list_available_apps`) vs `:435-440` (`list_enabled_agent_apps`)
  - `core/app/list_apps.py:31,37,69-73` — the `[Available Apps]` tab the agent actually sees is built from `list_enabled_agent_apps(agent_id)`

## Problem

The simulator's `{"command":"apps"}` observation lists every app in the global registry, not the apps the selected agent can actually use:

```python
# sim_agent_service/simulator.py:591-597
elif command in ("apps",):
    apps = services["app_registry"].list_available_apps()
    data = [
        {"app_id": a.app_id, "name": a.name, "description": a.description, "icon": a.icon}
        for a in apps
    ]
```

`list_available_apps()` reads the global `apps` table (~129 rows). But both the agent's own `[Available Apps]` tab (`core/app/list_apps.py:31`) and the simulator's execute gate (`simulator.py:616-621`) use `list_enabled_agent_apps(agent_id)` — only apps installed **and** enabled for that agent. So a human rehearsing sees ~129 "available" apps, then almost any of them fails:

```python
# sim_agent_service/simulator.py:619-620
record = agent_app_mgr.get_agent_app(agent_id, app_id)
if record is None or not record.is_enabled:
    err = error_result(f"App '{app_id}' is not installed or not enabled for this agent")
```

Both surfaces are labelled "Available Apps", so the observation actively misrepresents the tab-authoritative world: the human's rehearsal inventory is a superset the agent can never execute against. The only way to discover the mismatch is to trigger an execute error. This is not #247 (which covers only the *waste* of persisting this payload into past actions and explicitly keeps the full catalog in the returned result — it never questions which catalog is correct), nor #330/#486 (registration/REST mutations), nor #001/#034 (both done; execute/open gating, not the observation's data source).

## Why it matters (vision link)

`VISION.md:22-23` — "Every app human-drivable through the simulator ... a human must always be able to step into the agent's shoes." `VISION.md:35-36` — the auditor's lens flags "anything a human can't observe via the simulator"; here the human observes a capability set the agent cannot actually use, so the rehearsal is unfaithful. `VISION.md:4-5` — the agent's world is rebuilt from tabs, so an `apps` observation should reflect that tab world, not the global registry. `agent.md:38-42` — the simulator is the contract.

## Suggested fix

Simulator-only change (`sim_agent_service/` is not frozen; no core edit needed).

1. In `simulator.py:591-597`, source the `apps` observation from the selected agent's installed/enabled set via `services["agent_app_mgr"].list_enabled_agent_apps(agent_id)` — the same call and record shape used by `core/app/list_apps.py:31` — so it mirrors the `[Available Apps]` tab.
2. If the global registry view is still useful for humans, return both explicitly keyed — e.g. `{"enabled": [...], "registered": [...]}` with counts — and update the help text at `:1086` so the difference is visible without triggering an execute error. Keep the result bounded so this does not reintroduce #247's bloat.
3. Verify by observation: in `python -m cli_service.server -s`, for an agent with only a few apps installed, compare `{"command":"apps"}` with the `[Available Apps]` section of `{"command":"context"}`, then execute one listed and one unlisted app. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
