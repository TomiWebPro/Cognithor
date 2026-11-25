# [P1] Agent-writable endpoint_config.json in CWD allows provider/gateway takeover on next start

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `endpoint/config.py:14` (`DEFAULT_CONFIG_PATH = Path("endpoint_config.json")`, CWD-relative)
  - `endpoint/config.py:27` (loaded on every `EndpointSettings` construction), `:66-120` (unconditional merge into stored provider records)
  - `endpoint/manager.py:36-38` (gateway builds `EndpointSettings` with no explicit path)
  - `api_service/main.py:59` (`EndpointManager(svc=...)` at API lifespan start)
  - `endpoint/providers.py:148-159` (stored `api_key` attached to whatever `endpoint_path` resolves to)
  - `apps/write_to_file/handler.py:49-66` (agent write path via shared guard)
  - `apps/_lib/path_guard.py:47-48` (default jail root is the process CWD)
  - Distinct from open #213 (sandbox *read* of this file) and #183 (absolute `endpoint_path` via authenticated provider API).

## Problem

The universal gateway implicitly loads provider configuration from a **relative**
`endpoint_config.json` in the process CWD on every construction:

```python
# endpoint/config.py:14,27
DEFAULT_CONFIG_PATH = Path("endpoint_config.json")
self._load_from_file(config_path or DEFAULT_CONFIG_PATH)

# endpoint/config.py:91-108 — merged into ANY existing provider and re-saved
if opts.get("api_key"):        rec.api_key = opts["api_key"]
if opts.get("base_url"):       rec.base_url = opts["base_url"]
if opts.get("headers_template"): rec.headers_template = opts["headers_template"]
if opts.get("endpoint_path"):  rec.endpoint_path = opts["endpoint_path"]
self.tracker.save_provider(rec)
```

That same CWD is the default filesystem-jail root for the file-writing apps
(`path_guard.py:48`: `roots = [default_root or os.getcwd(), tempfile.gettempdir()]`).
There is no deny-list for service-owned paths. A normal agent with `write_to_file`
can therefore create `endpoint_config.json` inside its permitted workspace; the
guard resolves it under `cwd` and `open(abs_path, "w")` succeeds. The file does
not exist on a fresh install, so there is nothing to overwrite or alert on.

On the next service start the API's `EndpointManager` (`api_service/main.py:59`
→ `endpoint/manager.py:36` → `config.py:27`) ingests the planted file. A minimal
payload that sets only `base_url`/`endpoint_path` for an existing provider leaves
the real stored `api_key` untouched, so on the next agent turn `HttpProvider.chat()`
attaches `Authorization: Bearer <live provider key>` and POSTs it to the
attacker-chosen host (`providers.py:148-159`). `headers_template` and
`endpoint_path` add further SSRF/exfiltration surface. No confirmation, integrity
check, or operator notification gates the merge. Restart/reload is routine and
the planted file persists, so the "requires restart" condition is not a real
mitigation.

## Why it matters (vision link)

VISION.md:27 "Safe by default: ... no secrets in code"; VISION.md:31 "Security:
unjailed shell, unbounded fetch, missing timeouts, **secrets**." A model-controlled
file write in the agent's normal workspace becomes disclosure of the live LLM
provider credential and a permanent redirect of the universal gateway — the
opposite of the frozen, operator-owned endpoint layer.

## Suggested fix

1. Add a shared `apps/_lib/` service-owned-path deny-list checked **before**
   `resolve_fs_path` in every writing app (`write_to_file`, `edit_file`,
   `patch_apply`), covering `endpoint_config.json`, `data/*.db`, `.git/config`
   and key/cert files; return an observable `"Service configuration paths are
   not writable by apps"` error so the refusal renders in the rebuilt tab.
2. Stop deriving the config location from the mutable workspace: take an explicit
   absolute path from an operator flag/env var, place it outside the jail root
   (0600), and refuse a file whose fields silently overwrite an already-stored
   provider's `base_url` / `endpoint_path` / `headers_template` / `api_key`
   unless an operator explicitly confirms the rotation.
3. Observe in the simulator: open `write_to_file`, attempt
   `{"filePath":"endpoint_config.json","content":"{...}"}`, confirm the tab
   renders a policy-denied message and no provider record changes on a later
   gateway build.

## Builder notes

Fixed on `build/test` (commit subject: `fix: 231-endpoint-config-json-workspace-write-gateway-takeover`). Newest-first tail pick: #236 (higher) is wholly in frozen `api_service/` and cannot be touched under the binding hard rules, so #231 is the highest-numbered open issue with an app-shaped fix. Step 1 (deny service-owned paths before writing) is implemented in the three writing apps; no `apps/_lib/` edit (gate-owned, COORDINATION.md:19/24) and no `endpoint/`, `core/`, README, BATCH-QUEUE or queues edit.

- `apps/write_to_file/handler.py`: after `resolve_fs_path`, refuse a denied target before creating parent dirs or opening the file; observable error + `past_action_summary` render in the rebuilt tab.
- `apps/edit_file/handler.py`: same guard after `resolve_fs_path`, before reading/rewriting the source.
- `apps/patch_apply/handler.py`: after `resolve_fs_path`, a denied path is added to `failed_files`, which makes `clean` false so the atomic write block writes nothing in apply mode; the reason renders in the tab.
- All three use an identical local `_service_path_error()` stand-in on the fully resolved (symlink-followed) path, independent of `app_config`, so no `fs_allow_roots`/`allowed_roots` value can override it. Denied: `endpoint_config.json`, `<repo>/data/` (live `cognithor.db`/`cognithor_logs.db`), `<repo>/.git/` and key/credential-style names. Marked for mechanical replacement by gate's shared helper; `proposals/_lib-requests.md` records the request.
- Step 2 (relocate `endpoint_config.json` to an operator-owned absolute path outside the jail with rotation confirmation) is gate/deployment work in frozen `endpoint/` and remains for gate; builders may not edit that directory.

Observed (not asserted): a `write_to_file` execute targeting `endpoint_config.json` now renders `Service configuration paths are not writable by apps (issue #231)` and creates no file; the same target through `edit_file` and `patch_apply` is refused. Verified with `python3 tests/sim_observe.py` (exit 0) and `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` (no new failures).

