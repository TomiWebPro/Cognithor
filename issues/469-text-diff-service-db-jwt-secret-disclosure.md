# [P0] `text_diff` reads raw service-DB bytes and discloses the live JWT signing secret

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/text_diff/handler.py:65-94` — `_read_side()` calls `resolve_fs_path(candidate, app_config, default=base, expect="file")` at `:71` then `open(resolved, "r", encoding="utf-8", errors="replace")` at `:78`; there is **no service-owned-path deny-list** between resolution and read
  - `apps/text_diff/handler.py:13,76-85,91` — `_MAX_INPUT_CHARS = 200_000`; the bounded-read window added for #224 makes up to 200k chars of any in-jail file available to the diff
  - `apps/text_diff/handler.py:97-129,134-150` — `execute_text_diff()` routes `a_path`/`b_path` to `_read_side`; the raw unified diff is returned in `result["diff"]` (capped to 12,000 chars / 400 lines, not by content policy)
  - `apps/text_diff/handler.py:242-253` — on a labeled tab the whole result is persisted via `_update_tabs`, so a secret-bearing diff is replayed in every rebuilt context
  - `apps/read_from_file/handler.py:12-41,90-104` — the non-overridable `_service_path_error()` deny-list that `text_diff` omits (sqlite_query carries the same copy)
  - `apps/_lib/path_guard.py:35-64,99-119` — default allowed roots are the repo CWD plus temp; the guard checks containment only and permits `data/cognithor.db`
  - `api_service/database.py:22,92-108` — `secret_key` is generated with `secrets.token_hex(32)` and stored in `data/cognithor.db` table `api_config`
  - `api_service/auth.py:14-17,50-52,87-104` — that exact value signs and verifies every JWT
  - `issues/338-csv-table-service-db-secret-bypass.md:49-50,70-73` — the open `csv_table` issue names `text_diff` only as a companion fix site, not as the subject of its repro or guard

## Problem

`resolve_fs_path()` permits `data/cognithor.db` because the service DB lives under the default workspace root. `read_from_file` and `sqlite_query` deny service-owned paths after resolution; `text_diff` goes straight from the containment check to decoding the file as UTF-8 with `errors="replace"`:

```python
# apps/text_diff/handler.py:67-85
raw_path = "" if path is None else str(path).strip()
if raw_path:
    base = str(app_config.get("working_dir") or ".").strip() or "."
    candidate = raw_path if os.path.isabs(raw_path) else os.path.join(base, raw_path)
    resolved = resolve_fs_path(candidate, app_config=app_config, default=base, expect="file")
    ...
    with open(resolved, "r", encoding="utf-8", errors="replace") as fh:
        ...
```

SQLite's binary format is not a barrier. A plain diff against an empty inline side yields the first ~200k chars of the DB as added lines, but the 12,000-char result cap cuts off before the secret (it lands at line 92 of 689 in this checkout). The agent can shift the result window onto it by supplying the earlier lines as the `a` inline side — i.e. re-sending the bounded text it already saw — so the secret line becomes the first added line. Verified read-only against this checkout, comparing to `api_config.secret_key` without printing the value:

```text
data, _, _ = _read_side(None, "data/cognithor.db", {}, "after")
secret line index = 92 of 689
prefix = "\n".join(data.splitlines()[:92])

execute_text_diff(a=prefix, b_path="data/cognithor.db",
                  context_lines=0, max_lines=400, app_config={})
  -> success=True, exact_signing_secret_present_in_diff=True, diff_chars=12074

execute_read_file("data/cognithor.db")
  -> success=False, error="Service configuration paths are not accessible to apps (issue #182)"
```

The signing key is then present in the execute result, the past action, and — for a labeled tab — every subsequent context rebuild (`apps/text_diff/handler.py:242-253`). An agent that recovers it can forge JWTs with `api_service/auth.py`, defeating the API's authentication boundary. The human rehearsing in the simulator sees only a benign "diff two files" tab, so the disclosure is invisible from the agent's own world.

## Why it matters (vision link)

VISION.md:8 makes JWT the security boundary and VISION.md:26-27/31 require "no secrets in code" and name secrets and path-jail escapes as first-class security lenses. `#182` shipped a deny-list to keep the service DB out of apps' reach, but this alternate reader bypasses it and returns the very key that signs every token — a privilege escalation, not merely an opaque DB read. VISION.md:22-23 also requires a human to be able to step into the agent's shoes through the simulator; here the jailed tab-world hides a live credential leak. The fix is app-local, so it fits VISION.md:12-15 extension-only growth.

## Suggested fix

App-shaped, one session; no `core/` or `apps/_lib/` edit.

1. In `apps/text_diff/handler.py::_read_side` (`:65-94`), immediately after `resolve_fs_path`, apply the same non-overridable local guard as `apps/read_from_file/handler.py:23-41`: reject `<repo>/data/`, `<repo>/.git/`, and the denied filenames/suffixes (`cognithor.db`, `cognithor_logs.db`, `.env`, `.git-credentials`, `.key`, `.pem`, …) even when `fs_allow_roots` explicitly includes them. Return `path_error_result(...)` with an observable denial message, as `read_from_file` does.
2. Audit the remaining `resolve_fs_path()` + raw `open()` readers for the same omission (see #338's suggested fix step 2); request centralization through a `_lib` proposal — builders must not edit gate-owned `apps/_lib/`.
3. Observe, don't assert (agent.md rule 1): in `python -m cli_service.server -s` / `tests/sim_observe.py`, confirm an ordinary workspace file still diffs, while `data/cognithor.db`, a symlink alias to it, and the inline-alignment input above are denied **before any bytes are read** — no secret appears in the execute result, rebuilt tab, or past action.

Not a duplicate of open #338: that issue's repro, priority, and guard are `csv_table`-specific and it lists `text_diff` only as a suggested companion fix site; if #338 is closed with a csv_table-only patch this path stays open (the same disjoint-app companion pattern as #209/#282 and #252/#255). Not #182 (fixed only `sqlite_query`/`read_from_file`), #224 (bounds read *memory*, not which files may be read), #443 (tab replay of diff text, not secret disclosure), or #318 (OS file permissions). No open issue is dedicated to `text_diff` disclosing the JWT signing key.

## Builder notes

Fixed app-locally in `apps/text_diff/handler.py` (no core/`_lib` edit, per the
issue's "no `_lib` edit" instruction).

- Added the same #182 service-path stand-in used by `read_from_file`
  (`_service_path_error`, `_PROJECT_ROOT`, denied `data`/`.git` dirs and
  config/key filenames/suffixes).
- `_read_side()` calls it immediately after `resolve_fs_path()` and raises
  `PathAccessError` before `open()`; `execute_text_diff()` catches that through
  the existing error path and returns `success=false` with
  `error="Service configuration paths are not accessible to apps (issue #182)"`.
  No bytes are read, so neither the result, the past action, nor a labeled
  tab can replay the signing key.
- The check runs on the resolved real path, so a symlink alias is denied even
  when the allow-listed root contains it.

Evidence (temp root, sentinel `cognithor.db`, secret at line 100): the pre-fix
inline-alignment exploit (`a = first 99 lines`, `b_path = db`) returned the
sentinel in `result["diff"]`; post-fix the same call returns `success=false`
with the policy error and the sentinel is absent from the whole result. An
ordinary two-file diff still renders `-b`/`+c`.

Tests: `tests/test_apps_text_diff_service_db_secret_fix.py` (new regression);
`tests/test_apps_text_diff_service_db_secret_disclosure_baseline.py` flipped
from known-baseline to fixed expectations (guard present and ordered before
`open()`; `_read_side` raises; aligned diff denied); `tests/test_apps_text_diff.py`
unchanged and passing.

Commit: the single `fix: 469 ...` commit on `p0/secret` that contains this note
(`git log -1 --format=%h -- issues/469-text-diff-service-db-jwt-secret-disclosure.md`).

