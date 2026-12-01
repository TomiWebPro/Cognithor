# [P2] Interactive CLI (`-i`) is a third control plane that reshapes the agent world with no cause line or replayable command

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `cli_service/server.py:33,165-196` — `DB_PATH = PROJECT_ROOT / "data" / "cognithor.db"`; `-s` calls `simulation_main()` (`:187-189`), `-i` calls `interactive_main()` (`:192-194`). Both modes therefore open the **same authoritative database**.
  - `cli_service/interactive.py:61-68` — module-global `CONFIG` dict with `agent_mgr` / `app_registry` / `agent_app_mgr` slots.
  - `cli_service/interactive.py:113-131` — `_init_services()` fills `CONFIG` with **private** `AgentManager`, `AgentAppManager`, `AppTabManager`, `TimeService`, `DiaryService`, `AlarmService` instances and starts its own `AlarmScheduler`.
  - `cli_service/interactive.py:457,482,495,509,523,537,551,593,608` — `cmd_agents_menu()` writes `context_window`, `max_past_actions`, `show_context_window`, `agent_can_change_max_past_actions`, `show_notes`, `show_diary`, `show_time`, `model_ref`, `backup_model_ref` straight through `CONFIG["agent_mgr"]`.
  - `cli_service/interactive.py:751,779,806,809,922` — `cmd_apps_menu()` calls `install_app` / `uninstall_app` / `disable_app` / `enable_app` / `set_app_config` straight through `CONFIG["agent_app_mgr"]`.
  - `cli_service/interactive.py:1523,1536,1549,1557` — `cmd_time_menu()` calls `time_svc.set_config(...)` on the private `CONFIG["time_svc"]`.
  - `sim_agent_service/simulator.py:235-240,332-335,1190-1204` and `core/agent/runner.py:78-93` — both dispatch paths re-read these agent flags from the same DB every turn; `show_notes`/`show_diary` delete/keep the `__notes__`/`__diary__` tabs at `simulator.py:332-335`.
  - `grep -rn "record_action" cli_service/ --include=*.py` → **0 matches**.
  - `grep -rnE "install_app|enable_app|disable_app|show_notes|show_diary" core/agent/ sim_agent_service/ --include=*.py` → no brace command in either dispatch path.

## Problem

`python -m cli_service.server -i` is a menu-driven operator console that mutates the same authoritative agent/app/time tables the API and both dispatch paths read, but it is a **third control plane** with no representation in the agent's tab world:

```python
# cli_service/interactive.py:61-68,113,118
CONFIG: dict = {"config_mgr": None, "tracker": None, "agent_mgr": None,
                "app_registry": None, "agent_app_mgr": None, ...}
...
CONFIG["agent_mgr"] = AgentManager(svc=svc)
CONFIG["agent_app_mgr"] = AgentAppManager(svc=svc)
```

```python
# cli_service/interactive.py:523,537 — flags the REST update route will not accept
agent_mgr.update_agent(agent.agent_id, show_notes=new_val)
agent_mgr.update_agent(agent.agent_id, show_diary=new_val)
```

```python
# cli_service/interactive.py:922
agent_app_mgr.set_app_config(agent.agent_id, target.app_id, _json.dumps(values))
```

Consequences observed in code:

1. Toggle `show_notes` off in the `-i` menu, then drive `python -m cli_service.server -s`. `simulator.py:332-333` drops the notes tier from the rebuilt context, yet `__past_actions__` has no cause row and no brace command exists to reproduce the change — the human sees a world that changed without an in-world reason.
2. Install / enable / disable / reconfigure an app in the menu (`interactive.py:751/779/806/809/922`). `__list_apps__` and every subsequent `execute` change, again with no cause row and no replayable command — the same contract gap #486 documents for the REST routes, but on a different surface that survives the #486 fix.
3. The CLI can flip `show_notes`, `show_diary`, `show_context_window` and `model_ref`, which #489 explicitly scopes out of `PUT /agents/{id}` ("not accepted by this route and deliberately out of scope"). The operator console can therefore produce world states that neither the REST API nor the simulator can narrate, breaking human simulation in both directions.
4. `cmd_time_menu()` writes time config through a private `TimeService` held in a global dict rather than through a tab or the shared writer — the same shape #334 flags on `PUT /time/config`, again on a different surface.

Not a duplicate of open issues: #486 is titled "**REST-only** per-agent app install/enable/config" and cites only `api_service/routers/apps_router.py:174-271`; it never mentions `cli_service/interactive.py` or the `CONFIG` dict. #489 is scoped to `PUT /agents/{id}` and explicitly excludes `show_notes`/`show_diary`; the CLI sets both plus `show_context_window`, `model_ref` and `backup_model_ref` through different code. #334 covers the REST `PUT /time/config` route. #479, #477, #188 and #346 are the only issues touching `cli_service/interactive.py` and concern displayed safety flags, the config-schema form, the QR password leak and missing tests respectively — none covers world mutation. No issue title names the interactive menus or the operator console as a mutation channel.

## Why it matters (vision link)

`VISION.md:22-23` — "a human must always be able to step into the agent's shoes." `VISION.md:35-36` — the auditor's lens names "anything a human can't observe via the simulator" as a vision break. `VISION.md:4-5` — the world is rebuilt from tabs every turn; a mutation that deletes a memory tier or changes which apps are executable, with no cause line and no replayable command, makes the human's observed world incomplete and unreproducible. `agent.md:38-42` — the simulator is the contract, so a transition it cannot drive breaks that contract. `COORDINATION.md:8-20` defines single-writer ownership; three independent surfaces writing the same tables guarantees the observability fixes for any one surface leave the others open.

## Suggested fix

No new capability logic in core, and no change to the extension-only rule:

1. Introduce one bounded operator-mutation helper in a non-frozen layer (`cli_service/` or `apps_service/`) used by **both** the `-i` menus and the REST routes, so every successful change writes exactly one compact `__past_actions__` cause row (field/app id + transition only — never rendered tab bodies or config blobs). This makes the #486/#489/#334 fixes cover the CLI too.
2. Add replayable brace commands to **both** `AgentRunner` and `simulator._dispatch` via the existing `core/agent/command_input.py` normalizers (or route both dispatch paths and the REST/CLI surfaces through the same writer), so a human can reproduce each transition from the simulator. Keep the menus as thin prompt-only front ends over the helper.
3. Verify by observation (agent.md rule 1): toggle `show_notes` in `-i`, open `-s`, read `__notes__` and `__past_actions__`, confirm one cause line explains the missing tier and the same command reproduces it; repeat for one app enable/config change; run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
