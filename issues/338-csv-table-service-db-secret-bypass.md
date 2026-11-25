# [P0] csv_table bypasses the service-path deny-list and returns the live JWT signing secret

- Status: open
- Area: security
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/csv_table/handler.py:188-203` — resolves an in-jail path and immediately opens it as text; no service-owned-path check precedes the read
  - `apps/csv_table/handler.py:259-286,297-317` — returns decoded cells in `rows`; `:388-412` passes model-controlled parameters and persists successful rows into tab state
  - `apps/_lib/path_guard.py:35-64,99-119` — default roots include the repository CWD, and the guard checks containment only
  - `apps/read_from_file/handler.py:12-41,90-104` — the existing non-overridable service-path deny-list and enforcement that `csv_table` omits
  - `apps/text_diff/handler.py:65-85` — sibling raw-file reader also resolves and opens a path without the service-path check
  - `api_service/database.py:15-28,92-108` — `data/cognithor.db` stores the generated JWT `secret_key`
  - `api_service/auth.py:50-52,87-104` — that exact value signs and verifies JWTs

## Problem

`resolve_fs_path()` permits `data/cognithor.db` because the service DB lives under
the default workspace root. `read_from_file` and `sqlite_query` explicitly deny
service-owned paths after resolution, but `csv_table` goes straight from the
containment check to `open()`:

```python
# apps/csv_table/handler.py:188-203
abs_path = resolve_fs_path(file_path, ..., must_exist=True, expect="file")
with open(abs_path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
    ...
    reader = csv.reader(f, delimiter=delim)
```

SQLite's binary format is not a barrier. A model can select NUL as a one-character
delimiter, disable the header, and request the maximum preview. The reader splits
the database bytes into cells, `_clean_cell()` replaces control bytes, and the
result includes any sufficiently large contiguous secret value.

Verified read-only against this checkout's live DB, comparing returned cells to
the stored `api_config.secret_key` in memory without printing the value:

```text
execute_csv_table("data/cognithor.db", delimiter="\x00",
                 has_header=false, head=100, maxChars=40000,
                 maxScanRows=50000)
  -> success=True, returned_rows=100, exact_secret_present_in_rows=True

execute_read_file("data/cognithor.db")
  -> denied by the issue #182 service-path guard
```

The secret is returned in the execute result and, for a labeled tab, persisted by
`csv_table` at `handler.py:403-412`. `text_diff` has the same missing policy check
before its file reads and should be closed in the same pass.

## Why it matters (vision link)

`VISION.md:8` makes JWT the security boundary, `VISION.md:26-27` requires safe
defaults and protected secrets, and `VISION.md:31` names secrets as a first-class
security lens. This alternate reader bypasses the shipped #182 protection and
gives an agent the signing key used by `api_service/auth.py`, enabling JWT
forgery rather than merely reading an opaque database. It also violates the
`VISION.md:22-23` expectation that a human can safely rehearse the agent's world:
the supposedly jailed CSV app exposes service credentials through its tab.

## Suggested fix

App-shaped, one session:

1. In `csv_table`, immediately after `resolve_fs_path`, apply the same
   non-overridable service-path policy as `read_from_file` before `open()`.
   Reject `<repo>/data/`, `<repo>/.git/`, service config filenames and key/token
   files even when `fs_allow_roots` explicitly includes them.
2. Add the identical check to `text_diff._read_side` and audit the remaining
   `resolve_fs_path()` + raw `open()` readers for the same omission. Builders must
   not edit gate-owned `apps/_lib/`; use the existing local-guard pattern and
   request centralization through the normal `_lib` proposal path.
3. Observe through `python -m cli_service.server -s`: an ordinary workspace CSV
   still previews; `data/cognithor.db`, a symlink alias to it, and the equivalent
   `text_diff` path are denied before any bytes are read; no secret appears in the
   result, rebuilt tab, or past action.

Non-duplication: done #182 fixed only `sqlite_query` and `read_from_file`; done
#231 added the corresponding write guard only to `write_to_file`, `edit_file`,
and `patch_apply`. This is a different executable read call site with demonstrated
secret recovery. Open #318 concerns OS file permissions, #288 concerns app-source
RCE, and #302 concerns dataset persistence; none denies service paths in
`csv_table`/`text_diff`.

## Builder notes
