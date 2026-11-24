# [P2] Text sanitization (control-char strip + newline normalization) reimplemented in five apps

- Status: done
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `apps/stage_digest/handler.py:41,52-58` (`_CONTROL_RE`, `_clean_str`)
  - `apps/workflow/handler.py:28,39-45` (`_CONTROL_RE`, `_clean_str`)
  - `apps/pdf_reader/handler.py:28-29,40-51` (`_CONTROL_RE`, `_BLANKS_RE`, `_sanitize_text`)
  - `apps/image_describe/handler.py:34,45-59` (`_CONTROL_RE`, `_sanitize_text`)
  - `apps/csv_table/handler.py:26,37-47` (`_CONTROL_RE`, `_clean_cell`)
  - `apps/_lib/output.py` (`truncate_text`) covers truncation but not sanitization

## Problem
Five media-dept apps share the byte-identical regex `_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")` and the same core chain (`None→""`, normalize `\r\n`/`\r`, strip `\x00`, `_CONTROL_RE.sub(" ", ...)`, then truncate). `_clean_str` in `stage_digest` and `workflow` is verbatim identical apart from the default cap. The other three add thin app-specific wrappers on the same core (collapse blank lines / flatten to one line / cap cell width). #012/#015/#053 and `proposals/_lib-requests.md` cover truncation and budgeting but never mention sanitization or control-char stripping (repo-wide doc grep: no hits).

## Why it matters (vision link)
VISION.md:34 "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." The sanitize half of "make arbitrary text tab-readable" is duplicated five times while the truncate half was already centralized.

## Suggested fix
Gate adds `apps/_lib/output.py::sanitize_text(value, *, max_chars=None, single_line=False, collapse_blanks=False) -> str` implementing the shared core (reusing `truncate_text`). Then `stage_digest`/`workflow` drop `_clean_str` + `_CONTROL_RE`; `pdf_reader` passes `collapse_blanks=True`; `image_describe` passes `single_line=True`; `csv_table` passes `max_chars=_CELL_MAX`. All five already import from `_lib/output.py`. Behavior must be identical; observe one smoke per app. (Gate is sole editor of `apps/_lib`.)

## Builder notes

Shared-helper issue (build/test): `apps/_lib/output.py` is gate-owned, so no
`_lib/` edit and no app-handler change was needed — inspected all five copies
and found no safe local de-drift to do before the helper lands.

- `stage_digest:52` and `workflow:39` `_clean_str` are byte-identical, including
  the 200-char default (`workflow` names it `_STEP_STR_CHARS = 200`). No local
  divergence to normalize.
- The other three are thin app-specific wrappers around the same core, so
  changing them locally would alter observable output: `pdf_reader:40` decodes
  bytes and collapses blank lines (cap applied later by the caller),
  `image_describe:45` handles bytes/list values and flattens to one line, and
  `csv_table:43` deliberately does **not** `.strip()`.
- All five share the identical `_CONTROL_RE` and all five already import
  `truncate_text` from `apps/_lib/output.py`.

Filed `REQUEST: apps/_lib/output.py — sanitize_text shared text-sanitization
core (issue #106)` in `proposals/_lib-requests.md` with an explicit API
(`max_chars`, `marker`, `single_line`, `collapse_blanks`, `strip`), the exact
ordered core, all five copy sites with current line numbers, and gate-acceptance
notes (rendered text byte-identical; the `marker="..."` vs default
`"\n... [truncated]"` difference and `csv_table`'s missing strip must be
preserved). Distinct from the #012/#015/#053, #105 and #089 requests; grep
confirmed no prior sanitization request existed.

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures. No `_lib`/core/README/BATCH-QUEUE/queue edits.

Commit: `fix: 106-shared-text-sanitization-helper`
