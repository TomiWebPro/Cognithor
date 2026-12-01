# [P1] Next request-echo batch: `csv_table`, `code_scan`, `code_gate`, `commit_message` pay 1k–5k tokens/turn for one model-supplied line

- Status: done
- Area: waste
- Found: 2026-11-28 by cognithor-audit (issue-finder run)
- App/core paths:
  - `apps/csv_table/handler.py:328-340` — `Agent:` / `Requested file:` (`params["filePath"]`) / `Filter:` (`filterColumn`, `filterMode`, `filterValue`) are appended raw; `:346` repeats the path in `File:` when the result has none.
  - `apps/csv_table/handler.py:374` — only guard is `truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)`: a whole-interface character budget, not a per-field or per-line bound.
  - `apps/code_scan/handler.py:1000-1008` and `apps/code_gate/handler.py:784-792` — `Mode:` and `Path:` echoed raw, then `truncate_lines(rendered, max_lines=50)` with **no `max_chars`** argument.
  - `apps/_lib/output.py:19-37` — `truncate_lines` defaults to `max_chars=8000`, so a single oversized line survives intact; truncation by line count does nothing to a one-line input.
  - `apps/commit_message/handler.py:360-361` — `Input: path {params.get('path') or res.get('path')}` echoed raw; `:397-400` final `truncate_lines(..., max_chars=_INTERFACE_MAX_CHARS)` (4,000).
  - `core/app/app_manager.py:1136,1191` — interface cache is cleared and every open tab re-rendered on each context build, so the cost is paid on every turn.

## Problem

Measured with the real renderers and a 20,000-char model-supplied value in each request field:

| app.field | rendered chars | longest line | tokens/turn (cl100k) |
|---|---:|---:|---:|
| `csv_table.filePath` (+ `filterColumn`/`filterValue`) | 10,070 | 9,956 | 5,010 repeated chars / 2,382 ordinary prose |
| `code_scan.path` | 8,070 | 7,956 | ~2,000 |
| `code_gate.path` | 8,070 | 7,956 | ~2,000 |
| `commit_message.path` | 4,070 | 3,951 | ~1,000 |

Each value is persisted in `agent_open_apps.params` (the model supplies it via `open`) and then re-emitted verbatim as one line on **every** rebuild. The existing caps count total characters, never line width: one giant line consumes the entire budget and evicts the columns/preview/counts that make the tab useful, so the human observer sees a wall of junk instead of the table or scan result. `code_scan`/`code_gate` are especially worth naming because `issues/470-...:14,55` holds them up as the *correct* `truncate_lines(max_lines=50)` exemplar — that pattern is ineffective against the exact input class these request echoes accept.

This is the next disjoint batch in the established request-echo family. #274 names only `web_search`/`file_search`/`memory_search`/`list_directory`/`terminal`; #470 names `test_coverage_map`/`test_scaffold`/`test_selector`/`patch_sketch`; #473 names ten others (and covers the same single-line-bypass mechanism only for `image_describe`); #295, #416, #390, #308, #494 and #321 name further disjoint sets. None of these four apps is named by any open issue — `issues/*csv_table*` are about ReDoS (#109/#124/#208), service-DB secret disclosure (#338), row-preview replay (#412) or diff parsing (#491), not the request echo.

## Why it matters (vision link)

`VISION.md:24-26` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` lists "verbose interfaces, untruncated listings, duplicate context" as the waste lens, and `VISION.md:22-23` requires a human to be able to step into the agent's shoes — a capped interface whose useful content has been evicted by the request echo is not observable. The fix stays inside each app's renderer, so it fits `VISION.md:12-15` extension-only growth with no core edit.

## Suggested fix

App-local only; no core and no `apps/_lib/` edits (the existing `apps/_lib/output.py::truncate_text` is already importable):

1. In each of the four renderers, cap every model-controlled request field with `truncate_text(..., max_chars=120-200)` *before* appending it to `request_lines`, with a visible `...` marker. Leave the identifying label (`Requested file:`, `Filter:`, `Mode:`, `Path:`) intact.
2. `csv_table`: cap `filePath`, `filterColumn` and `filterValue` separately, and suppress the duplicate `File:` line at `:346` when it merely repeats the bounded `Requested file:` value.
3. `code_scan`/`code_gate`: in addition to the per-field cap, pass an explicit `max_chars` to the final `truncate_lines` instead of relying on the 8,000-char default, so a future long *result* line cannot repeat the same bypass.
4. Keep the full value in tab params for `execute` — bound only what is displayed (per #274/#473). Do not change result-row caps or any `config_schema`.
5. Verify by observation, not assertion (`agent.md:27-42`): open each tab with a 20k-char path in `python -m cli_service.server -s`, read the rendered interface with your own eyes and confirm a short preview plus marker, that the columns/preview rows are still visible, and that `execute` still uses the original path. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

