# [P2] Glob magic detection / anchor splitting duplicated across three code-scanning apps

- Status: done
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/dep_guard/handler.py:34, 117-136` (`_MAGIC`, `_has_magic`, `_glob_anchor`)
  - `apps/change_impact/handler.py:32, 116-135` (same trio)
  - `apps/test_coverage_map/handler.py:31, 106-125` (same trio)

## Problem
Three handlers carry a byte-identical pair of helpers that split a user glob (e.g. `src/**/*.py`) into a non-glob anchor directory (for guarded `os.walk`) plus a relative glob (for `fnmatch`):

```python
_MAGIC = ("*", "?", "[")

def _has_magic(s: str) -> bool:
    return any(ch in s for ch in _MAGIC)

def _glob_anchor(pattern: str) -> tuple[str, str]:
    """Split a glob pattern into a non-glob anchor dir and a relative glob."""
    is_abs = pattern.startswith("/")
    parts = [p for p in pattern.replace("\\", "/").split("/") if p != ""]
    magic_at = len(parts)
    for i, part in enumerate(parts):
        if _has_magic(part):
            magic_at = i
            break
    anchor_parts = parts[:magic_at]
    rel = "/".join(parts[magic_at:])
    ...
```

These are used in each app's `_collect_paths` to decide where the guarded walk starts — i.e. they directly affect file-discovery scope and jail behavior. No existing leverage issue covers them: #130 is `os.path.commonpath` containment, #120 is inline-text/path source loading, #005 is `format_size`/`normalize_path`, #089 is numeric coercion. This trio is not in `apps/_lib/`.

## Why it matters (vision link)
VISION.md:34: "missing shared helpers in `apps/_lib/` that N apps reimplement." Three hand-maintained copies of glob-boundary logic can drift (e.g. handling `**`, absolute paths, or separators), producing inconsistent discovery/jail behavior across the code-scanning apps; a future fix must be applied three times.

## Suggested fix
Gate adds `has_glob_magic(s)` and `split_glob_anchor(pattern) -> (anchor_dir, rel_glob)` to `apps/_lib/` (e.g. `fs.py`), then migrates `dep_guard`, `change_impact`, and `test_coverage_map` to import them, deleting local copies. Preserve exact behavior; observe one smoke per app that the same files are discovered for a representative glob. Gate is sole editor of `apps/_lib/`.

## Builder notes

Shared-helper issue (build/test): `apps/_lib/fs.py` is gate-owned (COORDINATION.md
line 19), so no `_lib/` edit. The issue snapshot is partly stale — `dep_guard`
no longer exists (gate SPEC merge), while the same trio is live in two more
handlers: `code_gate` and `code_scan`. Audited all four live copies with AST
extraction: results were already identical across 28 patterns (`**`, `?`,
`[...]`, backslashes, absolute/doubled-slash paths, empty/padded patterns), but
the code came in three different shapes (typed `_has_magic` helper, inline
`any(... for ch in MAGIC)`, compressed one-liner) — a real future-drift hazard
on code that decides discovery scope and jail behaviour.

De-drifted all four to one byte-identical local stand-in (AST-verified):
`change_impact:120`, `test_coverage_map:106`, `code_gate:119`, `code_scan:275`
now carry the same `_MAGIC` / `_has_magic` / `_glob_anchor` bodies, each with a
`#141` stand-in comment; the two `code_*` apps' inline magic checks at their
`_collect` call sites now call `_has_magic` too. A before/after 28-pattern probe
was byte-identical — no discovery, jail or rendered-output change.

Filed `REQUEST: apps/_lib/fs.py — has_glob_magic + split_glob_anchor (issue
#141)` in `proposals/_lib-requests.md` with the exact proposed API, all four
live call sites, the stale-`dep_guard` caveat, the equivalence evidence and a
gate-acceptance note (import with unchanged discovery/error policy; one smoke
per app). Distinct from #005/#098/#120/#130/#131. No core, `_lib`, README,
BATCH-QUEUE or queue edits.

Verified: `python3 tests/sim_observe.py` exits 0; `python3 -m pytest
tests/test_apps_file_search.py -q` shows no new failures.

Commit: `fix: 141-shared-glob-magic-anchor-helper`
