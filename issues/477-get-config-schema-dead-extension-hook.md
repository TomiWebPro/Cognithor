# [P1] `get_config_schema()` is a documented extension point with zero consumers — dynamic per-app config is unconfigurable

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27)
- App/core paths:
  - `core/app/app_manager.py:408-410` (default `AppHandler.get_config_schema()` stub returning `[]`)
  - `apps/app_requirement_explaination.md:159-178` (documents it as the handler-level dynamic config-schema hook; line 178 claims "The CLI reads this schema")
  - `cli_service/interactive.py:860-870` (config form reads only `manifest["config_schema"]`; prints "App … has no configurable settings" otherwise)
  - `api_service/routers/apps_router.py:56-72` (`GET /apps/{app_id}/config-schema` reads only `manifest["config_schema"]`)

## Problem

The author contract documents a handler-level config-schema hook that nothing
ever calls. `grep -rn 'get_config_schema' . --exclude-dir=.git` finds only the
definition and the doc — no call site anywhere, and `grep -rln 'def get_config_schema' apps/ --include=handler.py`
returns 0 files:

```python
# core/app/app_manager.py:408-410
@staticmethod
def get_config_schema() -> list[dict]:
    return []
```

```python
# apps/app_requirement_explaination.md:159-161,178
### `get_config_schema() -> list[dict]` (optional static method)
Override to declare what per-agent configuration your app accepts. This is
an alternative to `config_schema` in the manifest dict — the handler-level
version can compute the schema dynamically:
...
The CLI reads this schema when the user opens the "Configure app for agent"
menu, and renders a form for each field.
```

But the CLI config form and the API config-schema route read only the manifest
key:

```python
# cli_service/interactive.py:865,870
config_schema = m.get("config_schema", [])   # m is the manifest dict
...
print_warning(f"App '{target.app_id}' has no configurable settings")
```

```python
# api_service/routers/apps_router.py:69
schema = manifest.get("config_schema", [])
```

An app author who follows the documented dynamic-config path gets a handler
whose settings never appear in the CLI form or the API route, so an operator
cannot configure them and the app's `_app_config`-driven behavior is pinned to
its built-in defaults. This is the same class of defect as the now-fixed
`get_action_summary()` dead hook (#169), but for configuration instead of the
past-actions record.

## Why it matters (vision link)

VISION.md:12-15 — "Growth is extension-only. New capability =
`apps/<id>/manifest.py + handler.py`, zero core edits" — and VISION.md:22-23 —
"Every app human-drivable through the simulator … a human must always be able
to step into the agent's shoes." `apps/app_requirement_explaination.md` is part
of the extension contract (agent.md:25); a documented app-shaped config path
that leads to an unconfigurable app breaks that contract. Because the inert
stub lives in frozen `core/`, the fix cannot land in an app dir — it needs the
same gate decision #169 required.

## Suggested fix

Follow the #169 precedent, choosing one contract and making doc + code agree:

- Preferred, no core behavior change: delete the dead `get_config_schema()`
  stub (`core/app/app_manager.py:408-410`) and rewrite
  `apps/app_requirement_explaination.md:159-178` to state that apps declare
  config via the manifest `config_schema` key only. Keep the CLI and
  `GET /apps/{app_id}/config-schema` behavior unchanged.
- Or, if dynamic config is intended: wire
  `handler.get_config_schema()` into both
  `cli_service/interactive.py:865` and
  `api_service/routers/apps_router.py:69` (fall back to the manifest key).
  Note this is a `core/`/API change and needs a gate decision — do not leave a
  silent dead hook.

Verify by observing (not asserting): a probe app with a handler-level
`get_config_schema()` but no manifest key shows its fields in both the CLI
"Configure app for agent" menu and `GET /apps/{id}/config-schema`.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

