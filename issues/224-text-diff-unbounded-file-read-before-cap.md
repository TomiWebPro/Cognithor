# [P2] `text_diff` reads both files fully before applying its 200k-char cap

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/text_diff/handler.py:13` (`_MAX_INPUT_CHARS = 200_000` — the intended bound)
  - `apps/text_diff/handler.py:64-81` (`_read_side`, offending `fh.read()` at `:72`)
  - `apps/text_diff/handler.py:112-137` (both sides loaded, then diffed)
  - Contrast: `apps/read_from_file/handler.py` (bounded streaming loop from #086), `apps/edit_file/handler.py` / `apps/write_to_file/handler.py` (1 MiB guards from #066)

## Problem

`_read_side` resolves a path through `resolve_fs_path` (a path-containment
guard, not a size guard) and then reads the whole file into memory:

```python
# apps/text_diff/handler.py:68-78
base = str(app_config.get("working_dir") or ".").strip() or "."
candidate = raw_path if os.path.isabs(raw_path) else os.path.join(base, raw_path)
resolved = resolve_fs_path(candidate, app_config=app_config, default=base, expect="file")
with open(resolved, "r", encoding="utf-8", errors="replace") as fh:
    data = fh.read()                       # unbounded: full decoded file
...
capped, was_truncated, _ = truncate_text(data, max_chars=_MAX_INPUT_CHARS, ...)
```

The declared `_MAX_INPUT_CHARS = 200_000` cap is applied **after** the read, so
it bounds the result but not the allocation. `execute_text_diff` calls
`_read_side` twice (`:113-114`) and then feeds both capped strings to
`difflib.unified_diff` (`:122-129`), so a single execute on two large files
materializes both entire decoded texts before any truncation. Sibling file
apps were explicitly hardened for this same class: `read_from_file` streams
with a bounded window (#086), `edit_file`/`write_to_file` reject oversized I/O
before touching the file (#066). `text_diff` was left behind and no open issue
covers it (#075 only concerns persisted interface text; #104 concerns app-config
resolution). A model induced to diff a large log or generated artifact can
stall or OOM the simulator/agent turn with no structured error.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default ... timeouts enforced" and VISION.md:31
security lens: an unbounded whole-file read is an unresponsive-turn vector.
VISION.md:24-25 "Lean and fast" is also undermined — the agent pays full I/O
and allocation cost for a result that is immediately truncated to 200k chars.

## Suggested fix

App-shaped, one session, no core or `apps/_lib/` edits:

1. Before reading, check `os.path.getsize(resolved)` against a fixed byte budget
   (e.g. 1 MiB, never raiseable by per-agent config) and return a structured
   error through `path_error_result` / a `text_diff failed: file too large`
   result when exceeded — the #066 pattern.
2. Alternatively or additionally, stream at most `_MAX_INPUT_CHARS + 1` chars
   and stop, reusing the bounded-reading approach from
   `apps/read_from_file/handler.py` so `input truncated` is reported truthfully
   without ever holding the whole file.
3. Keep small-file behavior byte-for-byte identical; preserve `a_source` /
   `b_source`, `truncated` and `past_action_summary` fields so the interface and
   past actions stay truthful.
4. Per agent.md testing rules, observe in `python -m cli_service.server -s`: a
   normal small diff still renders, and an oversized `a_path` returns a bounded
   "too large" or "input truncated" result within one turn.

## Builder notes
Fixed on `build/test` (app-shaped; no core or `apps/_lib/` edits). Replaced
`fh.read()` in `_read_side` with a bounded chunked loop (`_READ_CHUNK_CHARS =
64*1024`) that reads at most `_MAX_INPUT_CHARS + 1` chars, following the #086
streaming pattern in `read_from_file`. Peak allocation is now O(cap + chunk)
instead of the whole decoded file, while `truncate_text` still reports
`input truncated` truthfully and small-file behavior is byte-for-byte unchanged.
Observed via the handler path (`/tmp/opencode/obsrun/observe_224.py`): a small
file diff still renders (`changed=False`, no truncation); a 400k-char path
returned success with `(input truncated)` in `a_source`/`b_source`,
`truncated=True`, a bounded 12,072-char diff and 0.002s runtime — no full-file
materialisation. `python3 tests/sim_observe.py` exit 0; `python3 -m pytest
tests/test_core_command_set_parity.py tests/test_apps_file_search.py
tests/test_apps_run_diagnose.py tests/test_apps_text_diff.py -q` → 27 passed.
Commit: `fix: #224 bound text_diff file reads at the 200k-char cap`.

