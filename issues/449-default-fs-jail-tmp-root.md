# [P1] Default FS jail unconditionally grants every agent read/write of the shared world-writable /tmp

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/_lib/path_guard.py:2-4` (docstring claim "workspace-only by default"), `:35-49` (`get_allowed_roots` default), `:74-119` (`resolve_fs_path` containment)
  - `apps/read_from_file/handler.py:85-104,255`, `apps/write_to_file/handler.py`, `apps/edit_file/handler.py`, `apps/patch_apply/handler.py` (all use the shared guard with per-agent `_app_config`)
  - `apps/sqlite_query/handler.py:18-50` (`_service_path_error` — repo-scoped deny-list only)
  - Distinct from #182, #231, #288, #338 (service-owned paths inside the repo CWD, fixed with repo-scoped deny-lists; none removes the separate `tempfile.gettempdir()` root) and #305 (mentions the temp dir only as context for buffered output).

## Problem

The shared filesystem guard documents a workspace-only default but actually grants the entire system temp directory to every agent with no config change:

```python
# apps/_lib/path_guard.py:2-4
"""Filesystem path guard for Cognithor apps.

Default policy: paths must resolve under allowed roots (workspace-only by default).
"""
...
# apps/_lib/path_guard.py:47-48
    if not roots:
        roots = [default_root or os.getcwd(), tempfile.gettempdir()]
```

With no `fs_allow_roots` / `allowed_roots` in app config, `get_allowed_roots()` resolves to `['/home/tomi/Cognithor', '/tmp']`. Because `resolve_fs_path()` is the single guard used by every filesystem app, an agent can read and write the whole shared temp tree by default:

- `/tmp` is `drwxrwxrwt` (world-writable, `1777`); `resolve_fs_path("/tmp/issue_index.tsv")` passes containment and `read_from_file` returns its contents.
- On this box `/tmp/opencode` is `0700` and owned by the same UID the harness runs as, so same-UID scratch files — including the short-lived credential temp files described in the global push procedure — are readable by an agent.
- Arbitrary write/clobber of any `/tmp` path (PID files, sockets, other sessions' scratch) is allowed, and any local user can plant files or symlinks there as a hostile-input channel.

The service-path deny-lists added for #182/#231/#288/#338 only match repo-relative paths (`data/`, `apps/`, `endpoint_config.json`, `.git/`, key/cert basenames), never `/tmp`, so they do not close this.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: terminal jailed ... no secrets in code"; `VISION.md:31` — secrets and path-jail escapes are a first-class security lens; `VISION.md:8` — the JWT/secret security boundary includes temp credential files. The documented workspace-only jail is the trust boundary for every FS app; an unconditional, shared, world-writable second root silently voids it.

## Suggested fix

App-shaped, gate-owned (`apps/_lib/` per `COORDINATION.md:19,24`), one session:

1. Change `apps/_lib/path_guard.py:get_allowed_roots()` so the no-config default is a **per-agent private scratch directory under the workspace** (e.g. `<workspace>/.cognithor-scratch/<agent_id>`, created `0700`), never `tempfile.gettempdir()`. Keep `fs_allow_roots` / `allowed_roots` as the only way to widen roots, and keep the full-realpath containment check and symlink protections.
2. Until the gate lands that change, the five apps with local service-path stand-ins can add a local `/tmp` / shared-temp denial as a stopgap with an observable error.
3. Observe, don't assert: in `python -m cli_service.server -s`, confirm an ordinary workspace read still works, that `read_from_file` / `write_to_file` on `/tmp/...` are denied with a visible reason, and that a private scratch path still works. No `core/` edit.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

