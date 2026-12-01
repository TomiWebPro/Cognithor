# [P0] Agent-writable `apps/` source tree gives in-process code execution on handler re-import

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/_lib/path_guard.py:47-48` — default allowed root is the process CWD; no service-owned-path deny-list (`:99-136` only checks containment)
  - `apps/write_to_file/handler.py:59-74` — `os.makedirs` + `open(..., "w")`, no confirmation gate, no path deny-list; `apps/edit_file/handler.py`, `apps/patch_apply/handler.py` share the same guard
  - `core/app/app_manager.py:459-482` — `scan_app_handlers` calls `spec.loader.exec_module(module)` on every `apps/<id>/handler.py`
  - `apps_service/database.py:228-241` — `scan_apps_directory` calls `exec_module` on every `apps/<id>/manifest.py`
  - `api_service/main.py:66-67,82` — `apps_dir = PROJECT_ROOT / "apps"`, scanned at API lifespan start
  - `cli_service/interactive.py:964-969` — option 7 rescans the apps directory live, with no restart
  - Distinct from open #231 (same "agent-writable CWD" root cause, but its deny-list names only `endpoint_config.json`, `data/*.db`, `.git/config` and key/cert files — impact is credential exfiltration, not code execution), #182 (read-only secret disclosure), #2/#9/#69/#70 (terminal shell jails), #99/#213 (`python_sandbox` escapes)

## Problem

The filesystem jail's default root is the working directory, and the extension
directory that the harness imports and executes lives under that same root:

```python
# apps/_lib/path_guard.py:47-48
if not roots:
    roots = [default_root or os.getcwd(), tempfile.gettempdir()]
```

```python
# apps/write_to_file/handler.py:69-74
dir_path = os.path.dirname(abs_path)
if dir_path and not os.path.exists(dir_path):
    os.makedirs(dir_path, exist_ok=True)
with open(abs_path, "w", encoding="utf-8") as f:
    f.write(content)
```

When the service runs from the repo root (the normal invocation — `main.py:66`
builds `apps_dir` from `PROJECT_ROOT`, and #182 already establishes that
`data/`, a sibling of `apps/`, is inside the default jail root), a model with
the standard `write_to_file` app can write `apps/evil/handler.py` containing
arbitrary module-level Python. No confirmation is required, the guard resolves
the path under CWD, and `makedirs` creates the new app directory.

That file is then executed **inside the service process**:

```python
# core/app/app_manager.py:471-482
handler_path = entry / "handler.py"
if not handler_path.exists():
    continue
spec = importlib.util.spec_from_file_location(f"{app_id}.handler", str(handler_path))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
```

No `manifest.py` is even needed for this path. The trigger is either an API
restart (`api_service/main.py:82`) or the interactive simulator's "Rescan apps
directory" menu (`cli_service/interactive.py:964-969`) — live, no restart. The
executed module inherits access to the live JWT signing secret, SQLCipher key,
provider API keys, DB handles and outbound network, so this is full RCE, not
just data disclosure.

## Why it matters (vision link)

VISION.md:12-15 makes extension-only growth the one rule; here the extension
directory is an unauthenticated code-upload channel, the opposite of a frozen,
operator-owned core. VISION.md:27 "Safe by default: ... no secrets in code",
VISION.md:31 "Security: unjailed shell, unbounded fetch, missing timeouts,
secrets" and agent.md:25 "new capability = `apps/<id>/manifest.py +
handler.py`, zero core edits" all assume apps are trusted code the agent may
only *use*, never *author*. Fixing only #231's config-file deny-list would
leave this code-execution path completely open.

## Suggested fix

App-shaped first (gate owns `apps/_lib/` per COORDINATION.md:19,24):

1. Add a shared service-owned-path deny-list in `apps/_lib/path_guard.py`,
   evaluated **before** `resolve_fs_path`'s containment check and not
   overridable by per-agent `fs_allow_roots`, covering `apps/**`, `core/**`,
   `endpoint/**`, `api_service/**`, `apps_service/**`, `cli_service/**`,
   `sim_agent_service/**`, `data/*.db`, `.git/**`, key/cert/token files and
   root-level `.py` files. Apply it in `write_to_file`, `edit_file`,
   `patch_apply` and any other writing app; render an observable
   "Service source paths are not writable by apps" tab error.

Core-unavoidable second half: `scan_app_handlers` / `scan_apps_directory`
must refuse to `exec_module` any file whose realpath is outside an
operator-controlled install root (verify the resolved `entry` is inside a
trusted root that the agent cannot write before importing). Otherwise a file
planted before the deny-list shipped remains loadable.

Observe, don't assert: in `python -m cli_service.server -s`, open
`write_to_file` and attempt `{"filePath":"apps/evil/handler.py", ...}`; the tab
must show the policy denial, the directory must not be created, and a live
rescan (menu option 7) must report no new app. Also confirm ordinary scratch
writes still work.

## Builder notes

Fixed in one commit on `p0/exec` (`fix: 288 block agent write/import of app source`).

What changed:
- Write boundary (`apps/_lib/path_guard.py`): added the shared
  `service_path_error()` / `SERVICE_WRITE_DENIED`. It is evaluated on the
  realpath returned by `resolve_fs_path` and is independent of `app_config`, so
  no `fs_allow_roots` value can override it. Denied: `apps/`, `core/`,
  `endpoint/`, `api_service/`, `apps_service/`, `cli_service/`,
  `sim_agent_service/`, `secure_db_service/`, `log_service/`,
  `agents_service/`, root-level `.py` files, `data/`, `.git/`, the #231 secret
  file names, and key/cert suffixes.
- `apps/write_to_file/handler.py`, `apps/edit_file/handler.py`,
  `apps/patch_apply/handler.py`: their three byte-identical #231 stand-ins were
  replaced by imports of the shared helper. `patch_apply` records the denial in
  `failed_files`, which makes `clean` false and prevents the atomic write.
- Import boundary (`apps_service/source_guard.py`, new): both discovery paths
  (`AppTabManager.scan_app_handlers`, `AppRegistry.scan_apps_directory`) now
  refuse to `exec_module` an app directory that is a symlink or resolves
  outside the scanned apps root, and refuse a symlinked source or one that
  resolves outside its own app directory. Each refusal is logged and skipped,
  so one bad directory cannot abort discovery of the rest.

Evidence (observed):
- `python3 -m pytest -q tests/test_apps_source_import_rce_fix.py` → 9 passed:
  `apps/evil/handler.py` write denied and directory not created; the same
  through `edit_file` and `patch_apply` (file unchanged, `written=False`);
  ordinary scratch writes still succeed; a normal in-root app still registers;
  a symlinked handler and a symlinked manifest are refused with no import-time
  side effect; an out-of-root app dir is rejected. `path_guard._PROJECT_ROOT` is
  monkeypatched to a temp repo, so the real tree is untouched.
- `python3 -m pytest -q tests/test_apps_write_to_file.py
  tests/test_apps_edit_file.py tests/test_apps_patch_apply.py
  tests/test_core_tab_ops_discovery_cap_smoke.py
  tests/test_core_tab_ops_discovery_render_smoke.py` → 20 passed.
- The older auditor pins in
  `tests/test_apps_agent_writable_source_import_rce_baseline.py` assert the
  pre-fix behavior (write succeeds / no trust check) and are expected to flip
  red under the repo's KNOWN-BASELINE convention; the new regression file is
  the authoritative pin.

Residual risk (documented, not half-done): a source file already planted
*inside* `apps/` before this change still resolves in-root and would be
imported; distinguishing it from operator-installed code needs operator-signed
trust metadata (hashes/ownership) and a deploy-time reseed, which is
deployment/gate work. Writers other than the three deny-listed apps (e.g. the
terminal shell's own jail) are tracked by their own issues (#556, #152). The
shared deny-list plus the import boundary close the reported
`write_to_file`/`edit_file`/`patch_apply` → rescan RCE chain.

Commit: `fix: 288 block agent write/import of app source` (hash reported in the
task summary).

