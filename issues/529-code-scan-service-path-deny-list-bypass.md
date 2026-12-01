# [P1] `code_scan` reads service-denied credential files (`.env`, `*.pem`, `.git/config`) — the #182 deny-list is absent from this content reader

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/code_scan/handler.py:224-290` — `_read_text_source()` resolves paths through `resolve_fs_path()` (containment only, `byte_cap=MAX_BYTES` at `:287`); no service-path policy check
  - `apps/code_scan/handler.py:324-346` — `_collect_paths().add()` re-validates discovered files with `resolve_fs_path()` (`:338-343`) — jail containment only, never the non-overridable #182 deny-list
  - `apps/code_scan/handler.py:571-591` — `_secret_lines()` opens every collected `fp` and decodes it, then stores the excerpt (`:586-589`)
  - `apps/code_scan/handler.py:592-622` — `run_secret()` turns those excerpts into `findings[]` / `redacted_top`
  - `apps/code_scan/handler.py:1034-1038` — `CodeScanHandler.execute()` persists the result into the tab
  - `apps/read_from_file/handler.py:12-41` — local `_service_path_error()` stand-in for the gate-owned deny-list, which `code_scan` lacks
  - `apps/_lib/path_guard.py:35-64,74-119` — shared guard enforces allowed-root containment only; no service-path policy
  - `COORDINATION.md:19,24` — gate solely owns `apps/_lib/`; builders request shared helpers via `proposals/_lib-requests.md`

## Problem

Done #182 established a non-overridable policy that apps must not read service-owned / credential paths, and added a local `_service_path_error()` stand-in to five apps. `code_scan` is a **content** reader: it calls the same containment-only `resolve_fs_path()` but never applies the policy, so it reads and reports the very files those five apps refuse. Observed read-only on this checkout (cwd = repo root, temp is a default allowed root):

```
rf._service_path_error('/tmp/opencode/secprobe/.env')
  -> "Service configuration paths are not accessible to apps (issue #182)"

code_scan.execute({"mode":"secret", "path":"/tmp/opencode/secprobe/.env"})
  -> success=True, files_scanned=1
  -> findings=[{"severity":"high","rule":"assignment","file":"../../../tmp/opencode/secprobe/.env",
                "line":1,"message":"API_KEY assignment"}]
  -> redacted_top="sk-l********7890"
```

The denied `.env` is opened verbatim; the finding exposes the exact path, line number, variable name and the first/last four characters of the live secret. The same shape admits `.git/config`, `.git-credentials`, `.netrc`, `*.pem`, `*.key`, `*.p12`, `*.pfx` and `<repo>/data/*` (the JWT-signing-secret / password-hash DB), and the result — including `focus_hint` steering to `read_from_file` / `code_grep` — is persisted into the agent's tab.

```python
# apps/code_scan/handler.py:584-589 (_secret_lines)
for fp in _collect_paths(pats, cfg, wd, issues):
    try:
        with open(fp, "rb") as fh: data = fh.read(MAX_BYTES + 1)
    except OSError: continue
    if b"\0" in data[:8192]: continue
    out.append((os.path.relpath(fp, wd), data[:MAX_BYTES].decode("utf-8", errors="replace")))
```

`_collect_paths.add()` re-validates only against `resolve_fs_path()` (jail containment); a `.env` under an allowed root passes. This is the same content-disclosure class already filed for `code_grep` (#510), `diagnose` (#522) and `code_gate` (#524) — each content reader was treated as its own P1 — but `code_scan` is not named in any of them. #483 is the separate, P2 **metadata-only** enumeration class and does not cover secret-mode content extraction. `issues/177` is a done, fixed glob jail escape (`:338-344`), a different bug.

## Why it matters (vision link)

VISION.md:26-27 — "Safe by default: ... no secrets in code." VISION.md:31 — "Security: ... secrets" is a first-class audit lens. VISION.md:22-23 — the context rebuilt from tabs reports a false boundary: the agent's tab world shows a clean denial policy that this app silently violates, so a human rehearsing in the simulator cannot observe the real leak.

## Suggested fix

App-shaped, zero core edits: add the local `_service_path_error()` stand-in from `apps/read_from_file/handler.py:12-41` to `apps/code_scan/handler.py`, and call it on the fully resolved path in `_read_text_source()` (`:224`) and on every `fp` returned by `_collect_paths()` before `open()` in `_secret_lines()` (`:584`) and the other readers (`:400`, `:586`). Return the existing `path_error_result(...)` denial shape with an observable `past_action_summary` so no denied bytes reach `findings`, `redacted_top`, tabs or past actions. Keep containment, NUL sniff and caps unchanged. Per `COORDINATION.md:19,24`, do **not** edit gate-owned `apps/_lib/`; file a `_lib` request for the shared `deny_service_path` helper. Verify by observation (agent.md rule 1), not assertions: via `python -m cli_service.server -s`, confirm a normal `src/**/*.py` secret scan still works while `path=".env"`, `.git/config` and `*.pem` show a visible denial with no excerpt.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
