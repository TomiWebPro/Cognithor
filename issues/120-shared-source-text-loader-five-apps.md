# [P1] Inline-text-or-path source loader copy-pasted across five apps; no shared helper

- Status: done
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

App-local de-drift, no `apps/_lib/` edit (gate-owned). Issue #120's five named
apps no longer exist as separate dirs: gate's SPEC merges folded `lint_report`/
`secret_scan` into `code_scan` and `test_report`/`traceback_explain` into
`diagnose`; `commit_message` is still standalone. The drift is live in exactly
those three handlers, so those are the ones fixed.

Added an identical local `_read_text_source(...)` stand-in to each of
`apps/commit_message/handler.py`, `apps/code_scan/handler.py` and
`apps/diagnose/handler.py` — one parameterized loader covering inline text,
`working_dir` join, `resolve_fs_path`, cap+1 byte read, 8192-byte NUL sniff,
UTF-8 `errors="replace"` decode and `truncate_text`. Per-app policy stays
explicit at the call sites so every observable result/error is unchanged:
- `commit_message._read_source` → `text_cap=byte_cap=max_chars`, `label="diff
  file"`, `join_working_dir=True`, `error_with_path=True` (returns the original
  4-tuple, errors as `(exception, raw_path)`).
- `code_scan._read_direct` → `text_cap=MAX_TEXT`, `byte_cap=MAX_BYTES`,
  `label="file"`, `join_working_dir=True`, `strip_nul=True`, re-raises errors,
  keeps the 3-tuple.
- `diagnose._read_text` → `text_cap=n`, `byte_cap=n*2`, `label="log file"`,
  `trim_path=False` (raw path, no `working_dir` join), re-raises errors,
  keeps the 2-tuple `(text, bool(truncated))`.

The cross-app de-duplication itself awaits gate landing the shared helper: filed
`REQUEST: apps/_lib/input.py — shared inline-text-or-path source loader (issue
#120)` in `proposals/_lib-requests.md` with the proposed API, the three live call
sites and their exact flags, ten further handlers that share the core, and a
gate-acceptance note (drop local copies; output/errors byte-identical). Distinct
from the #005/#012/#015/#053/#106 path/truncation requests and #089 coercion.

Verified: a 45-case old-vs-new comparison across all three loaders (inline,
short/long text, no input, relative/absolute path, binary NUL, NUL past the
sniff window, invalid UTF-8, missing file, whitespace-padded path, large cap)
reported **0 mismatches** — outputs and exception types/messages are unchanged.
`python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures. No core/`_lib`/README/BATCH-QUEUE/queue edits.

Commit: `fix: 120-shared-source-text-loader-five-apps`
