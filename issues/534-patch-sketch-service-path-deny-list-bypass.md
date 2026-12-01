# [P1] `patch_sketch` (and four sibling readers) return contents of service-denied paths — the #182 deny-list is absent from these content readers

- Status: done
- Area: security
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/patch_sketch/handler.py:177-214` — `_acquire_source()` takes a model-supplied `path`, resolves it with `resolve_fs_path()` (jail containment only) and `open()`s it at `:197`; no service-path policy check. Its manifest (`apps/patch_sketch/manifest.py:23`) only *documents* the path as a ".py file" — nothing enforces that.
  - `apps/patch_sketch/handler.py:386-437` — `_build_result()` copies the source window verbatim into `failing_line`, `sketch` and `hunks[]` in the execute result.
  - `apps/patch_sketch/handler.py:522-532` — when a `tab_label` is supplied the whole result (including `sketch`/`hunks`) is persisted into `_update_tabs.params["result"]`, re-rendered on every later turn.
  - `apps/api_diff/handler.py:139-144,248-292` — `_read_source()` opens a directly named file (`path=".git/config"` → `files=[root]` at `:283-285`) with no deny-list.
  - `apps/call_site_audit/handler.py:133-138,182-205` — same containment-only read.
  - `apps/change_impact/handler.py:189-194,242-310` — same.
  - `apps/test_coverage_map/handler.py:245-250,167-227` — same.
  - `apps/read_from_file/handler.py:12-41` — the local `_service_path_error()` stand-in for the #182 policy that these five apps lack.
  - `apps/_lib/path_guard.py:74-136` — shared guard enforces allowed-root containment only; no service-path policy.
  - `COORDINATION.md:19,24` — gate solely owns `apps/_lib/`; builders request shared helpers via `proposals/_lib-requests.md`.

## Problem

Done #182 established a non-overridable policy that apps must not read service-owned / credential paths, and added a local `_service_path_error()` stand-in to five apps (`read_from_file`, `sqlite_query`, `write_to_file`, `edit_file`, `patch_apply`). Five **other** content readers call the same containment-only `resolve_fs_path()` but never apply the policy, so they hand the model bytes those five apps refuse.

Observed read-only on this checkout (cwd = repo root, `app_config={}`):

```
read_from_file._service_path_error('.git/config')
  -> "Service configuration paths are not accessible to apps (issue #182)"

patch_sketch._acquire_source({"path": ".git/config"}, {}, focus_line=7, ...)
  -> resolved = /home/tomi/Cognithor/.git/config
  -> source window =
       [remote "origin"]
           url = https://github.com/TomiWebPro/Cognithor
           fetch = +refs/heads/*:refs/remotes/origin/*

api_diff._read_source('.git/config', 2000)           -> read bytes: True
call_site_audit._read_source('.git/config', 2000)    -> read bytes: True
change_impact._read_source('.git/config', 2000)      -> read bytes: True
test_coverage_map._read_source('.git/config', 2000)  -> read bytes: True
```

For `patch_sketch` the denied bytes do not merely get opened — `_build_result()` copies them into `failing_line`/`sketch`/`hunks`, and `execute()` persists that full text into the tab when a `tab_label` is set (`handler.py:526-530`). The manifest promises a "Path-guarded .py file" but there is no extension check either, so `path=".env"`, `path="data/cognithor.db"` (binary sniff at `:200` rejects it, but `.env`/`.git-credentials`/`*.pem` are text) and `<repo>/.git/config` are all readable. On a real install those are live provider keys / host credentials, returned to the model in-turn and re-paid on every turn through the persisted tab.

The shared guard only answers "is this path inside an allowed root?" (`apps/_lib/path_guard.py:115-119`); it has no notion of service-owned paths, so a path that is inside the default workspace jail (which contains `data/` and `.git/`) passes unchallenged.

Non-duplication:
- #510 (`code_grep`), #522 (`diagnose`), #524 (`code_gate`), #529 (`code_scan`) each cover a **different** content reader; none names `patch_sketch`, `api_diff`, `call_site_audit`, `change_impact` or `test_coverage_map`. The precedent in those files is one finding per content-reader class.
- #483 is P2 and explicitly scoped to **metadata-only** enumeration (`list_directory`, `file_search`, `file_watch`), not raw-byte disclosure; it says "Keep #338/#469 scoped to their raw-byte readers".
- #338 (`csv_table`) and #469 (`text_diff`) are other apps with a different sink, and neither names these five.
- The #182/#231 fixes only added the stand-in to the five *named* apps; this is the incomplete-fix residue for the remaining readers.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, **no secrets in code**." `VISION.md:31` lists "secrets" as a first-class audit lens. A boundary that hides a file's bytes from `read_from_file` but hands the same bytes to the model through `patch_sketch` is not a coherent boundary. `VISION.md:22-23` requires the human rehearsing the turn to see the same truthful world as the agent — the tab shows a clean denial policy that these apps silently violate.

## Suggested fix

App-shaped where possible; no unilateral `apps/_lib/` edit (`COORDINATION.md:19,24`).

1. Gate proposal: add a non-overridable `deny_service_path(resolved, project_root)` helper to `apps/_lib/path_guard.py`, mirroring `read_from_file/handler.py:12-41` (reject `<repo>/data`, `<repo>/.git`, the denied filenames and key/credential suffixes, independent of `fs_allow_roots`/`allowed_roots`). Already requested by #510/#529 via `proposals/_lib-requests.md`; point this issue at that same helper.
2. Until the shared helper lands, add the same local `_service_path_error()` stand-in to `apps/patch_sketch/handler.py` and call it on the fully resolved path from `:196` **before** `open()` at `:197`. Return the existing `path_error_result(...)` denial shape with a `past_action_summary` so the refusal is visible in the rebuilt tab. Keep `resolve_fs_path()` containment, the binary sniff and all caps unchanged. Also enforce the documented ".py file" contract for `path` (or drop that claim from the manifest).
3. Apply the same stand-in to the `_read_source()` sinks in `apps/api_diff/handler.py:139`, `apps/call_site_audit/handler.py:133`, `apps/change_impact/handler.py:189` and `apps/test_coverage_map/handler.py:245` so no denied bytes reach a result or tab.
4. Verify by observation, not assertion (`agent.md` Testing rule 1): via `python -m cli_service.server -s`, confirm an ordinary `.py` sketch still works while `path=".git/config"`, `path=".env"` and `*.pem` show a visible denial with no source text in the result, the persisted tab or past actions. Recheck `read_from_file`'s denial stays identical.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.
