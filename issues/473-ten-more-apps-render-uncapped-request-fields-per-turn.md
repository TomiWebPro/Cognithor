# [P1] Ten more apps re-render uncapped model-supplied request fields on every context rebuild

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/code_grep/handler.py:374-387` — `Query:`, `Root:` and `Glob:` are appended raw from `params`; only the *result* rows are capped (`:403-407`)
  - `apps/git/handler.py:386-394` — `Operation:` / `Working dir:` echoed verbatim
  - `apps/text_diff/handler.py:182-191` — labels and `a_path` / `b_path` echoed verbatim in the request line loop
  - `apps/code_outline/handler.py:423-429` — `Path:` / `Target:` echoed verbatim
  - `apps/edit_plan/handler.py:531` — `Target:` echoed verbatim
  - `apps/write_to_file/handler.py:141-144` — `Target file:` from `params["filePath"]`, no cap
  - `apps/read_from_file/handler.py:191-193` — `Requested file:` from `params["filePath"]`, no cap
  - `apps/file_watch/handler.py:239-242` — `Requested path:` from `params["path"]` **and** `Path:` from `result["path"]`, so the same path is rendered twice when no separate result exists
  - `apps/sqlite_query/handler.py:488-494` — `Database:` echoes `os.path.abspath(os.path.expanduser(db_path))` verbatim, while `query` two lines below is capped at 200 chars (`:493`)
  - `apps/image_describe/handler.py:297-305,343-345` — `Requested file:` uncapped; the only guard is `truncate_lines(..., max_chars=10000)` at `:343`, which caps by character count, not line width, so a ~9,951-char single line survives
  - `core/app/app_manager.py:957-1012` — `generate_interface()`/`refresh_interfaces()` runs for every open tab on every context rebuild

## Problem

A model can open a tab with an arbitrarily long value in any of these request fields, and that value is re-emitted into the tab interface on **every** turn. Measured with the real `generate_interface()` renderers and `cl100k_base`, using a 20,000-char value in each field:

| app.field | rendered chars | tokens/turn | longest line |
|---|---:|---:|---:|
| `code_grep.query` | 20,089 | 2,529 | 20,009 |
| `code_grep.path` | 20,088 | 2,529 | 20,008 |
| `git.working_dir` | 20,121 | 2,536 | 20,015 |
| `text_diff.a_path` | 20,097 | 2,533 | 20,010 |
| `code_outline.path` | 20,140 | 2,543 | 20,008 |
| `edit_plan.target` | 20,186 | 2,549 | 20,010 |
| `write_to_file.filePath` | 20,132 | 2,538 | 20,009 |
| `read_from_file.filePath` | 20,149 | 2,548 | 20,010 |
| `file_watch.path` | 20,113 | 2,532 | 20,018 |
| `sqlite_query.dbPath` | 20,271 | 2,571 | 20,033 |
| `image_describe.filePath` | 10,070 | 1,285 | 9,951 |

Cost grows linearly with the model-supplied string and is paid on every tab rebuild, for every open tab. A single ~2.5k-token field stays below the #041 context-compaction threshold, so no safety net engages; the same prompt-injection that supplies the long value can open several such tabs. `image_describe` is a variant: a cap exists, but it counts total characters, so one giant line consumes the whole budget and no per-line bound or visible truncation marker is added. `file_watch` duplicates the path in two lines.

This is a companion to the existing request-echo issues with a deliberately disjoint app set, the convention #470 established:

- #274 names only `web_search`, `file_search`, `memory_search`, `list_directory`, `terminal`.
- #470 names only `test_coverage_map`, `test_scaffold`, `test_selector`, `patch_sketch`; #416 names URL fields in `feed_reader`/`html_to_text`/`http_api`; #390 `fetch_url`; #308 `python_sandbox`; #295 `call_site_audit`/`change_impact`; #321 the `edit_file` error path. None of these ten fields is named by any open issue.
- #409, #410, #427, #443, #444 are post-execute *result-row* replays, not request echoes. #059 bounded `sqlite_query`'s persisted result rows and query preview but deliberately left `dbPath` intact — the rendered `Database:` line was never bounded. #072 (done) made handlers *preserve* request context after execute, not cap it. #468 is a `terminal` output stream under a 200k cap, a different mechanism.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." VISION.md:33 names "verbose interfaces, untruncated listings, duplicate context" as the waste lens. The fix stays inside each app's renderer, so it fits VISION.md:12-15 extension-only growth.

## Suggested fix

App-local only; no core and no `apps/_lib/` edits (the truncation helpers there are already available for import):

1. In each named renderer, cap the request field with `truncate_text` from `apps/_lib/output.py` (a short bound such as 120-200 chars plus the existing truncation marker) before appending the line. Do not cap the keys/counts that identify which field it is.
2. `sqlite_query`: apply the same cap to the rendered `Database:` line while leaving `dbPath` in tab params and in `_compact_result_for_tab_params` unchanged (that path is already fixed by #059 and is a security concern, not the render).
3. `file_watch`: drop the second `Path:` line when it merely repeats `Requested path:`.
4. `image_describe`: apply a per-line width bound to the rendered request (or run the existing cap before assembling `request_lines`) and emit a visible truncation marker so a human can tell the path was shortened.
5. Observe via `python -m cli_service.server -s` / `tests/sim_observe.py` and READ the output: open a tab with a long value, verify a short preview plus marker and that execute still uses the original untruncated value (cap the display, not the request). No wording snapshots, one smoke per affected app's normal path.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

