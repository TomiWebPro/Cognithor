# [P2] Global app-registry `DELETE`/`PUT` silently reshapes every agent's tab world, then is reverted on the next startup scan

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (issue-finder run)
- App/core paths:
  - `api_service/routers/apps_router.py:115-125` (`DELETE /apps/{app_id}`), `:128-151` (`PUT /apps/{app_id}` writes `is_available`, `requires_confirmation`, `timeout_seconds`)
  - `apps_service/database.py:134-140` (hard `DELETE FROM apps WHERE app_id = ?`), `:249-261` (startup rescan re-registers deleted rows and forces `is_available=True`)
  - `api_service/main.py:67`, `sim_agent_service/simulator.py:145` — both startup paths call `app_registry.scan_apps_directory(...)`
  - `core/app/list_apps.py:42-45` (installed apps whose registry row vanished are silently skipped), `:58` (`{open_app:"<id>"}` affordance line disappears)
  - `core/app/app_manager.py:638-640` (`open_app` now raises `App '<id>' not found in registry`)
  - `sim_agent_service/simulator.py:591-601` (`apps` observation reads the global registry; neither `_dispatch` nor `help` exposes a registry delete/update command)

## Problem

Two REST endpoints mutate the **global** app registry — a world shared by every agent — with no past-action cause row and no brace command a human can issue or replay in the simulator:

```python
# api_service/routers/apps_router.py:121-125
existing = app_registry.get_app(app_id)
if existing is None:
    raise HTTPException(status_code=404, detail="App not found")
app_registry.unregister_app(app_id)          # apps_service/database.py:138: hard DELETE
return {"deleted": True}
```

`PUT /apps/{app_id}` (`:128-151`) likewise overwrites name, `is_available`, `requires_confirmation` and `timeout_seconds`. The consequences are immediate and global:

- `core/app/list_apps.py:42-45` skips every installed app whose registry row vanished, so the `[Available Apps]` tab loses the app and its `{open_app:"<id>"}` line (`:58`) with no explanation; `core/app/app_manager.py:638-640` turns `open_app` into an error.
- `grep -rn record_action api_service/ --include=*.py` is empty: no `__past_actions__` cause line is written.
- The simulator has no command that can produce this transition — it only reads the registry (`:591-601`) — so a human rehearsing cannot step into the agent's shoes or replay the change.

The mutation is also **non-durable**, which makes the world change doubly unexplainable. Both `api_service/main.py:67` and `sim_agent_service/simulator.py:145` call `scan_apps_directory()` at startup, and that scan unconditionally rewrites existing rows:

```python
# apps_service/database.py:249-261
existing = self.get_app(manifest.app_id)
if existing is not None:
    self.update_app(
        ..., is_available=True,                    # overwrites an operator's is_available=False
        requires_confirmation=manifest.requires_confirmation,
        timeout_seconds=manifest.timeout_seconds, ...
    )
```

So a deleted row silently reappears on restart, and a deliberately disabled app (`is_available=False`) or tightened `requires_confirmation` / `timeout_seconds` is silently reverted to manifest defaults. The next agent turn shows a different world with no cause line on either side of the transition.

Not a duplicate of #330 (`POST /apps` registers a handler-less phantom capability), #486 (per-agent install/enable/disable/config writes only — it explicitly scopes to `PUT /agents/{id}/apps*`), #348 (the inverse: discovery never removes rows for deleted *directories*), #479 (safety flags advertised but inert in dispatch), #490 (simulator `apps` observation reads the global registry), #332/#334/#335/#320 (other unobservable REST world mutations), or #288 (agent-writable `apps/` source RCE). No open issue names `DELETE /apps/{app_id}`, `PUT /apps/{app_id}`, or the startup flag overwrite.

## Why it matters (vision link)

`VISION.md:35-36` — the auditor's lens flags "anything a human can't observe via the simulator"; `VISION.md:22-23` — "a human must always be able to step into the agent's shoes." A global REST call removes an app from every `[Available Apps]` tab and flips `open_app` to an error with no cause line and no replayable command, so rehearsal diverges from the agent's world. `VISION.md:4-5` — the world is tabs rebuilt every turn, but the only record of this change lives outside tabs. `VISION.md:12-15` — "growth is extension-only ... manifest.py + handler.py, zero core edits"; a DB-only extension path that silently rewrites manifest-derived flags on restart bypasses that contract. `agent.md:27-42` — the simulator is the contract; a mutation it cannot produce or observe violates it.

## Suggested fix

Keep the REST endpoints (they are operator tooling) but make their effect durable and observable; no new capability logic in core.

1. Make registry state authoritative over the startup scan: in `apps_service/database.py:249-261`, do **not** overwrite operator-managed columns (`is_available`, `requires_confirmation`, `timeout_seconds`, name/description) for an existing app — refresh only manifest metadata that is genuinely derived (e.g. manifest JSON / version), or add an explicit `registry_overrides` table. Add a separate reconciliation command for intentional "reset all apps to manifest defaults" so the behavior is deliberate, not an implicit side effect of boot.
2. Give the global change an in-world cause: have `apps_router.py:115-151` emit a cause line into every affected agent's `__past_actions__` (and/or a system tab) naming the app, the operation and the actor, so the next context build explains why an affordance disappeared. Mirror that cause in the simulator's replay path or add an explicit simulator observation command for registry state, so a human can see the same transition.
3. Verify by observation (`agent.md:27-42`): disable one app via `PUT /apps/{id}`, confirm the simulator's `[Available Apps]` tab drops it with a visible cause, restart both API and `python -m cli_service.server -s` and confirm `is_available=False` and the cause persist. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-final (7fccdae, merged d253857): fix + regression test; targeted + sim_observe green.
