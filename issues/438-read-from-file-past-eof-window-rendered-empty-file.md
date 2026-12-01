# [P2] read_from_file renders "(empty file)" for a past-EOF window of a non-empty file

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/read_from_file/handler.py:230` — `out.append(content if content else "  (empty file)")`
  - `apps/read_from_file/handler.py:138` — `window_truncated = (offset + len(window)) < total_chars` is False when offset > EOF, so no truncation flag/next hint is emitted
  - `apps/read_from_file/handler.py:149-168, 216` — the result already carries truthful `char_count`, `offset`, `returned_chars` and the range line
  - `apps/_lib/interface.py:47-50` — only `success: False` results take `error_line()`; this is a `success: True` result, so the misleading branch is reached

## Problem

When the requested `offset` is at or beyond the file's character count, the
read succeeds with an empty window (`returned_chars = 0`, `truncated = False`)
and `generate_read_file_interface()` labels the window `(empty file)` even
though the file has content. Observed on this checkout with a 9,800-char /
100-line file and `offset=999999`:

```text
[read_from_file]
  Status: Open

  Requested file: /tmp/opencode/rff_sample.txt (offset=999999, max_chars=4000)
  File: /tmp/opencode/rff_sample.txt
  Size: 9.6 KB (9800 bytes), 100 lines, showing chars 999999-999999 of 9800

  (empty file)
```

The metadata is correct; only the body line is wrong. An agent (especially a
small brace-parsing model) that reads the rebuilt tab on a later turn, without
the original execute result, can conclude the file is empty and stop a research
loop, or waste a full re-read from offset 0 across many turns. This is a wrong
observation, not a style nit: it is the one place the tab lies about state.
Not covered by done #014/#086 (bounds/memory/count correctness), #051 (persisted
preview size), or #072 (request context) — none addresses the rendered label.
No issue in `issues/` mentions an empty-file render or past-EOF offset.

## Why it matters (vision link)

VISION.md:4-5 ("An agent's whole world is its open tabs ... rebuilt from
`generate_interface()`") and VISION.md:22-23 ("a human must always be able to
step into the agent's shoes"). A false `(empty file)` breaks both: the model
acts on a wrong world state and the human simulator cannot tell an empty file
from a bad offset. The fix costs zero tokens on normal turns.

## Suggested fix

One session, app-shaped, `apps/read_from_file/handler.py` only:

1. In `generate_read_file_interface.success_lines()` (line 230), branch on
   `offset >= total_chars` and render `  (no content at offset {offset} — past
   EOF of {total_chars} chars; re-run with offset <= {max(0, total_chars - 1)})`
   instead of `  (empty file)`. Keep the branch for a genuinely empty file
   (`total_chars == 0`) as `(empty file)`.
2. Leave `success: True`, `char_count`, `line_count`, `truncated`, the range
   line and the `Next:` hint logic unchanged. Do not add prose to the empty-tab
   hint at line 239 (paid every turn), and do not touch core or any manifest.
3. Observe in `python -m cli_service.server -s`: a past-EOF read shows the new
   hint with intact metadata; a zero-byte file still shows `(empty file)`; a
   normal windowed read (including a truncated one with a `Next:` line) renders
   exactly as before.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

