# [P1] Inline-text-or-path source loader copy-pasted across five apps; no shared helper

- Status: open
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `apps/commit_message/handler.py:109-133` (`_read_source`)
  - `apps/lint_report/handler.py:105-126` (`_read_source`)
  - `apps/secret_scan/handler.py:147-180` (`_read_sources`, plural variant)
  - `apps/test_report/handler.py:86-108` (`_read_source`)
  - `apps/traceback_explain/handler.py:91-109` (`_read_source`)
  - `apps/_lib/output.py` (`truncate_text`), `apps/_lib/path_guard.py` (`resolve_fs_path`)

## Problem

Five handlers reimplement the same "read source text from an inline `text`
param or from a `resolve_fs_path`-guarded file" loader: inline text ->
`truncate_text`; otherwise join `working_dir`, resolve with
`resolve_fs_path(..., expect="file", must_exist=True)`, `open(rb)`, read
`cap+1` bytes, sniff `b"\0" in data[:8192]`, decode with `errors="replace"`,
truncate. Representative copy:

```python
# apps/test_report/handler.py:93-105
raw_path = params.get("path", "")
if raw_path and str(raw_path).strip():
    resolved = resolve_fs_path(raw_path, app_config=cfg, expect="file", must_exist=True)
    with open(resolved, "rb") as fh:
        data = fh.read(max_bytes + 1)
    file_trunc = len(data) > max_bytes
    if b"\0" in data[:8192]:
        raise ValueError("log file appears to be binary (NUL byte found)")
    text = data[:max_bytes].decode("utf-8", errors="replace")
```

The copies have already drifted: `commit_message`/`lint_report`/`secret_scan`
join `working_dir` while `test_report`/`traceback_explain` pass the raw path;
`lint_report` additionally does `.replace("\0", "")`; byte caps differ
(`max_chars`, `_MAX_FILE_BYTES`, `max_chars*2`) and return arity differs
(2/3/4-tuple).

## Why it matters (vision link)

VISION.md:34: "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement." This is a five-way copy of input-plumbing logic with already
observable drift in path resolution and binary detection — exactly the boundary
that should live once in `apps/_lib/`. Not covered by #005 (fs size/path
helpers), #012/#106 (truncation/sanitization only), or #089 (numeric coercion).

## Suggested fix

Gate adds a shared loader in `apps/_lib/` (e.g. `input.py::read_text_source(s)`
/ `read_text_sources(...)`) implementing the common inline-or-guarded-file,
byte-cap, NUL-sniff, decode, and truncate behavior with explicit `working_dir`
and cap parameters. Refactor at least three of the five handlers to use it
without changing their result shape (preserve each app's cap and return tuple
at the call site). All five already import from `_lib/`; observe one smoke per
refactored app (inline text and path-guarded input) that output is unchanged.
Gate is the sole editor of `apps/_lib/`.

## Builder notes
(leave empty; builder fills in what it did + commit)
