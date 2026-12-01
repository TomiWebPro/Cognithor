# [P1] `code_grep` returns file contents from service-denied paths (`.git/config`, `.env`, `*.pem`) — the #182 deny-list is absent from this content reader

- Status: done
- Area: security
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `apps/code_grep/handler.py:255-264` — resolves the scan root with `resolve_fs_path()` (containment only); no service-path policy check
  - `apps/code_grep/handler.py:268-269` — `_DEFAULT_EXCLUDE_DIRS` (`:126-130`) filters `.git` only as a **child directory name**; the root itself is never checked, so `path=".git"` scans it
  - `apps/code_grep/handler.py:272-316` — `os.walk()` + `open(fp, "rb")`, gated only by `_within(os.path.realpath(fp), root)`; denied files under the root are opened and decoded
  - `apps/code_grep/handler.py:319-341` — matching lines are stored verbatim as `matches[].text` in the execute result and the persisted tab (replay/bloat tracked separately in #409)
  - `apps/read_from_file/handler.py:12-41,90-104` — the #182 local `_service_path_error()` stand-in denies `<repo>/data`, `<repo>/.git`, `.env`, `.git-credentials`, `.netrc`, `id_rsa*`, `*.pem`, `*.key`, `*.p12`, `*.pfx` before any byte is read
  - `apps/_lib/path_guard.py:35-64,74-119` — shared guard enforces allowed-root containment only, with no service-path policy
  - `COORDINATION.md:19,24` — gate solely owns `apps/_lib/`; builders request shared helpers via `proposals/_lib-requests.md`

## Problem

Done #182 established a non-overridable policy that apps must not read service-owned / credential paths, and added a local stand-in guard to five apps (`read_from_file`, `sqlite_query`, `write_to_file`, `edit_file`, `patch_apply`). `code_grep` is a **content** reader that calls the same containment-only guard but never applies the policy, so it reads the very files those five apps refuse. Observed read-only on this checkout with the real handlers and `app_config={}`, cwd = repo root:

```
read_from_file {"filePath":".git/config","maxChars":200}
  -> success=False, error="Service configuration paths are not accessible to apps (issue #182)"

code_grep {"query":"url","path":".git","file_glob":"config"}
  -> success=True, files_scanned=1,
     matches=[{"path":"config","line":7,
               "text":"\turl = https://github.com/TomiWebPro/Cognithor"}]
```

The exclusion set does not help: `dirnames[:] = [d for d in dirnames if d not in excluded]` applies to **children** of the walk, not to the resolved root, so naming a denied directory as `path` walks it directly. The same shape with `path="."` and `file_glob=".env"` / `.git-credentials` / `*.pem` returns credential **contents**, not just their names. On a real install these are live provider keys and host credentials; the execute result and the persisted tab hand them to the model and re-pay them on every turn. The #182 policy message ("Service configuration paths are not accessible to apps") is therefore false for this channel.

Non-duplication:
- #483 is P2 and explicitly scoped to **metadata-only** enumeration (`list_directory`, `file_search`, `file_watch` — path/size/mtime). It says "Keep #338/#469 scoped to their raw-byte readers; this issue covers the metadata-only class." This finding is **content** disclosure through a text-search app, a different sink and a higher severity. #483's step 2 only *suggests* auditing code_grep; no open issue describes or scopes this content-disclosure defect.
- #469 (`text_diff` raw DB bytes) and #338 (`csv_table`) are different apps with a different sink (binary DB dump), and neither names `code_grep`.
- #409 is about replay/bloat of match rows, not which files may be read.
- Done #177 was a `../` containment escape in `code_scan`/`code_gate`; here the path is fully inside the jail — the missing layer is the service-path deny-list.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, **no secrets in code**." `VISION.md:31` lists "secrets" as a first-class audit lens. A boundary that hides a file's bytes from `read_from_file` but hands the same bytes to the model through `code_grep` is not a coherent boundary. `VISION.md:22-23` requires the human rehearsing the turn to see the same truthful world as the agent.

## Suggested fix

App-shaped, one session; no `core/` edit.

1. Gate proposal: add a non-overridable `deny_service_path(resolved, project_root)` helper to gate-owned `apps/_lib/path_guard.py`, mirroring `read_from_file/handler.py:12-41` (reject `<repo>/data`, `<repo>/.git`, the denied filenames and key/credential suffixes, independent of `fs_allow_roots`/`allowed_roots`). Builders must not edit `_lib/` (COORDINATION.md:19,24).
2. Until the shared helper lands, add the same local `_service_path_error()` stand-in to `apps/code_grep/handler.py` and call it on the fully resolved `root` from `:259` **before** `os.walk()`. Also apply it to each `fp` before `open(fp, "rb")` at `:301` so a deny-listed file reached as a child is skipped. Return the same observable `path_error_result(...)` shape as `read_from_file`, with a `past_action_summary` so the refusal is visible in the rebuilt tab.
3. Keep `path` containment, symlink `_within()` protection, binary sniff and all caps (#208, #409) unchanged; this only adds the missing policy layer.
4. Verify by observation, not assertion (agent.md rule 1): via `python -m cli_service.server -s` / `tests/sim_observe.py`, confirm an ordinary workspace grep still works while `path=".git"`, `path="data"`, and `file_glob=".env"` (or `*.pem`) are denied with no file contents in the result, rebuilt tab or past action. Recheck `read_from_file`'s existing denial stays identical.
5. This is distinct from #483 (metadata class) and #409 (replay bloat); fixing either does not close this one.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

