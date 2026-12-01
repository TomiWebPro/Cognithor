# [P2] `PUT /agents/{id}` world-flags reshape the tab world with no cause line or replayable command

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (issue-finder run)
- App/core paths:
  - `api_service/routers/agents_router.py:243-273` — `update_agent` accepts `context_window`, `max_past_actions`, `agent_can_change_max_past_actions`, `show_time` and forwards them; no `record_action` call
  - `agents_service/database.py:142-180` — `update_agent` persists all four as authoritative agent fields via `COALESCE`
  - `core/app/app_manager.py:820-846` — `ensure_persistent_tabs` turns `show_time=False` into a raw `DELETE FROM agent_open_apps ... app_id IN ('__time__')`
  - `core/app/app_manager.py:872-896` — the same loop patches `__past_actions__` params (`max_past_actions`, `agent_can_change_max_past_actions`)
  - `core/agent/runner.py:78-93, 405-430` and `sim_agent_service/simulator.py:222-241, 410-425` — both paths re-read these flags every turn; only `max_past_actions` has an in-world `config` command, none exists for `show_time`, `context_window` or `agent_can_change_max_past_actions`
  - `grep -rn "record_action" api_service/ --include=*.py` → 0 matches

## Problem

One REST call silently changes which persistent tabs exist and how they behave:

```python
# api_service/routers/agents_router.py:258-269
show_time = payload.get("show_time")
status = payload.get("status")
record = agent_mgr.update_agent(
    agent_id=agent_id, ...,
    context_window=context_window,
    max_past_actions=max_past_actions,
    agent_can_change_max_past_actions=agent_can_change,
    show_time=show_time, status=status,
)
```

```python
# core/app/app_manager.py:836-846
if not show_time:
    hidden.add("__time__")
to_delete = [a for a in hidden if a in self._SYSTEM_PERSISTENT_APPS]
if to_delete:
    ph = ",".join("?" for _ in to_delete)
    self._svc.execute(
        f"DELETE FROM agent_open_apps WHERE agent_id = ? AND app_id IN ({ph})",
        [agent_id] + to_delete,
    )
```

With `show_time=False` the `__time__` tab is deleted outright; the next rebuild has no `[Time]` section, no pending-alarm listing, and no diary-date anchor. The agent-visible world changed materially, but `__past_actions__` has no cause row, no tab renders the transition, and neither dispatch path exposes a brace command that could produce it. `context_window`, `max_past_actions` and `agent_can_change_max_past_actions` behave the same way at the param level: their new *values* are rendered by `__context_window__`/`__past_actions__` (so the effect is visible), but the *cause* is not, and the only in-world command covering any of them is `config` for `max_past_actions` (runner `:417-425`, simulator `:410-425`). A human rehearsing the same agent in `python -m cli_service.server -s` sees a working clock and cannot step through the moment it was removed.

## Why it matters (vision link)

`VISION.md:22-23` — "a human must always be able to step into the agent's shoes." `VISION.md:35-36` — the auditor's lens explicitly names "anything a human can't observe via the simulator" as a vision break. `VISION.md:4-5` — the world is rebuilt from tabs every turn; a REST-only field that deletes a persistent tab with no in-world trace makes that world incomplete and unreproducible. `agent.md:38-42` — the simulator is the contract, so a transition it cannot drive breaks human simulation.

Not already filed: #335 is scoped strictly to the `status` field (a whole-turn freeze), #421 to `name` (an unbounded prompt line), #334 to the separate `PUT /time/config` route, #332 to `PATCH /tabs/{id}/persist`, #486 to per-agent app install/enable/config, and #256 to `show_notes=False` leaking note bodies. None names the four `update_agent` world flags above as REST-only, cause-less tab mutations; `show_notes`/`show_diary` are not accepted by this route and are deliberately out of scope here.

## Suggested fix

1. In `agents_router.update_agent`, when any of these four fields actually changes, emit one compact, bounded past-action cause row via the shared writer (`app.state.past_actions_svc` in `api_service/main.py`), mirroring the payload shape at `core/agent/runner.py:260-272`. Record only field names and values — never rendered tab bodies or config blobs.
2. Extend the existing `config` command in both `AgentRunner` and `simulator._dispatch` to accept `show_time` / `context_window` / `agent_can_change_max_past_actions`, using the shared `core/agent/command_input.py` normalizer so both paths stay byte-identical. A core/API exception is unavoidable here: agent-level flags are not writable through an app under the extension-only rule (`VISION.md:10-15`), and cross-agent observability is controlled by the dispatch paths — say so explicitly if a builder finds a way to avoid it.
3. Add one canonical, bounded line to the surviving `__time__` / `__context_window__` / `__past_actions__` tabs naming the last flag change, so the rebuilt world explains why a section vanished or a cap moved.
4. Verify by observation (agent.md rule 1): flip `show_time` via REST, reopen `python -m cli_service.server -s`, read `__past_actions__` and the rebuilt context, and confirm one cause line explains the missing clock tab and the same command reproduces it. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

