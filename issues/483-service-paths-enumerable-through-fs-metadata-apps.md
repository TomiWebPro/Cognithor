# [P2] Service-owned paths are enumerable through list/search/watch apps; the #182 deny-list is duplicated in only five apps

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/_lib/path_guard.py:35-64,74-119` — shared `get_allowed_roots()` defaults to the repo CWD + temp; `resolve_fs_path()` checks containment only and has no service-path policy
  - `apps/read_from_file/handler.py:15-41,90-104` — local, non-overridable `_service_path_error()` stand-in added for done #182
  - `apps/sqlite_query/handler.py:14-50`, `apps/write_to_file/handler.py`, `apps/edit_file/handler.py`, `apps/patch_apply/handler.py` — the other four copies of that same stand-in
  - `apps/list_directory/handler.py:36,53-94` — `resolve_fs_path()` then `os.scandir()`, no service-path check
  - `apps/file_search/handler.py:105,170-193` — resolve then walk, no service-path check
  - `apps/file_watch/handler.py:81,189-211` — resolve then snapshot/baseline persist, no service-path check
  - `api_service/database.py:15-17,92-108` — the live JWT-signing-secret / password-hash DB is `data/cognithor.db`, under the default workspace root
  - `COORDINATION.md:19,24` — gate solely owns `apps/_lib/`; missing shared helpers are filed as `_lib` requests, never edited by builders

## Problem

Done #182 established that service-owned paths must be inaccessible to apps and added a non-overridable local guard, but only to five apps. The shared guard every other app calls has no such policy, so an agent can still enumerate the service DB and other denied paths through apps that only list/search/stat a resolved root. Observed on this checkout by calling each handler's real `execute()` with `app_config={}` (read-only, no files modified):

```
read_from_file {"filePath":"data/cognithor.db","maxChars":60}
  -> success=False, error="Service configuration paths are not accessible to apps (issue #182)"

list_directory {"path":"data","maxEntries":5}
  -> success=True, entries=[{"name":"cognithor.db","type":"file","size":3198976},
                            {"name":"cognithor_logs.db","type":"file","size":32768}, ...]

file_search {"query":"*.db","path":"data","max_results":5}
  -> success=True, matches=[{"path":"/home/tomi/Cognithor/data/cognithor.db",
                             "name":"cognithor.db","type":"file","size":3198976}, ...]

file_watch {"path":"data/cognithor.db","previous_snapshot":[]}
  -> success=True, snapshot={".":{"type":"file","size":3198976,"mtime":...}}
```

The deny-list's own message ("Service configuration paths are not accessible to apps") is therefore false for these call sites: the absolute service-DB path, size and mtime are returned in the execute result and persisted into the tab, so they are re-paid on every turn. `apps/_lib/path_guard.py` is the single shared choke point, but its `get_allowed_roots()`/`resolve_fs_path()` deliberately allow `data/` and `.git/`; the policy exists only as five drifting hand-copied stand-ins. Open #338 (`csv_table`) and #469 (`text_diff`) cover two individual raw-byte readers, but neither is about metadata-only apps, and both only suggest "audit remaining readers" in passing — the systemic guard and the remaining class are unfiled.

## Why it matters (vision link)

VISION.md:26-27 — "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, no secrets in code." The service DB holds the live JWT signing secret; a jail that hides its bytes but happily reports its exact path, size and mtime to the model is not a coherent "safe by default" boundary. COORDINATION.md:19,24 makes the missing shared helper a gate-owned `_lib` request, not a builder core edit.

## Suggested fix

App-shaped, one session; no `core/` edit.

1. Gate proposal: add a non-overridable `deny_service_path(resolved, project_root)` helper to gate-owned `apps/_lib/path_guard.py`, mirroring `read_from_file/handler.py:15-41` (reject the repo's `data/` and `.git/` trees plus the denied filenames/suffixes, independent of `fs_allow_roots`/`allowed_roots`). Do not let builders edit `_lib/` themselves.
2. Callers: apply it immediately after each `resolve_fs_path()` in `list_directory`, `file_search`, `file_watch`, and audit the other metadata/scanning apps (`code_grep`, `code_outline`, `repo_map`, `diagnose`, `api_diff`, `call_site_audit`, `change_impact`, `toolchain_probe`) for the same omission. Return the same observable `path_error_result(...)` denial as `read_from_file`, so a human rehearsing the turn sees a clear reason.
3. Observe, don't assert (agent.md rule 1): via `python -m cli_service.server -s` / `tests/sim_observe.py`, confirm an ordinary workspace directory still lists/searches/snapshots, while `data`, `data/cognithor.db`, a symlink alias and `.git` are denied with no service path in the result, rebuilt tab or past action.
4. Keep #338/#469 scoped to their raw-byte readers; this issue covers the metadata-only class and the shared-helper gap, so closing either does not close this one.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

