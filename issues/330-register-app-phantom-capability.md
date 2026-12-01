# [P1] `POST /apps` registers a phantom capability with no handler, bypassing the manifest+handler contract

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/apps_router.py:75-112` (`register_app`), specifically `:101` (`manifest.type = "custom"`) and `:108-111` (DB insert with `directory=payload.get("directory")`)
  - `apps_service/database.py:111-132`, specifically `:127` (`is_available` bound to literal `1` regardless of any on-disk handler)
  - `core/app/app_manager.py:459-504` (`scan_app_handlers` imports only `apps/<id>/handler.py` from disk)
  - `core/agent/runner.py:754-764` (`"No handler registered for app: {app_id}"`)
  - `core/app/list_apps.py:31,58,69-76` (the phantom is still listed in `__list_apps__` and installable)
  - `grep -rn '"custom"' --include=*.py api_service/ apps_service/ core/ endpoint/ cli_service/ sim_agent_service/` returns only `apps_router.py:88,101` — nothing ever loads a handler for `type="custom"`

## Problem

`POST /apps` creates a new, available app from a JSON payload alone:

```python
# api_service/routers/apps_router.py:101-111
manifest.type = "custom"
...
record = app_registry.register_app(manifest, directory=payload.get("directory"))
```

`register_app` hard-codes `is_available = 1` (`apps_service/database.py:127`) without checking that any `apps/<id>/manifest.py` or `handler.py` exists. Discovery only registers handlers by importing `apps/<id>/handler.py` off disk (`app_manager.py:459-504`), and `type="custom"` has no loader anywhere in the repo. The result is a phantom capability: it appears in `__list_apps__`, an operator can install/enable it for an agent, `open_app` succeeds, but `execute` always fails:

```python
# core/agent/runner.py:756-757
err = {"error": f"No handler registered for app: {app_id}"}
```

So an agent is shown a tool in its tab-world that can never produce a result. This is a second, broken extension path alongside the sanctioned `manifest.py + handler.py` one.

Not already filed: no open issue names `POST /apps`, `register_app`, `type="custom"`, or registry-only apps. #288 is about *agent-writable* `apps/` source causing import RCE (code execution), not API-side phantom registration; #231 is `endpoint_config.json` takeover; #252/#255 are config-secret leaks; #212 is a hardcoded allowlist *inside* an app; #034/#040/#309 cover install gating and the "no handler" error result but not the registration route that manufactures the broken app.

## Why it matters (vision link)

`VISION.md:12-15` — "The one rule: **Growth is extension-only.** New capability = `apps/<id>/manifest.py + handler.py`, zero core edits." `VISION.md:22-23` — "Every app human-drivable through the simulator ... a human must always be able to step into the agent's shoes." A DB-only capability with no handler is neither: it is advertised to the agent but cannot be driven through either dispatch path, so the human's rebuilt world contains a tool that is permanently inert.

## Suggested fix

Keep `api_service/` frozen except as a thin validator over the file contract (the #310/#319 precedent): in `register_app`, require `<apps_dir>/<app_id>/manifest.py` and `handler.py` to exist and the posted manifest to match the on-disk `MANIFEST` before inserting the registry row; derive `is_available` from the on-disk scan in `apps_service/database.py:127` instead of the literal `1`. Alternatively, drop DB-only app creation entirely and let `AppRegistry.scan_apps_directory` be the sole registration path. Verify by observation: POST a custom app with no files and confirm it is rejected or never surfaced in `__list_apps__`; then confirm a real `manifest.py + handler.py` app still registers, opens and executes via `python -m cli_service.server -s`. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

