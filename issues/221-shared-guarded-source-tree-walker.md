# [P2] Nine scanner apps duplicate the guarded source-tree walker and exclude-dir policy

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (run #13272)
- App/core paths:
  - `apps/code_scan/handler.py:35,320-360` (`EXCLUDE`, capped/deadlined `_collect_paths`)
  - `apps/test_coverage_map/handler.py:27-30,163-226` (`_DEFAULT_EXCLUDE_DIRS`, uncapped walk)
  - `apps/call_site_audit/handler.py:33-36,165-207` (`_collect_files`)
  - `apps/change_impact/handler.py:28-31,240-324` (`_collect_files`)
  - `apps/api_diff/handler.py:24-27,261-271` (inline walk)
  - `apps/code_grep/handler.py:33-36,175-205` (inline walk)
  - `apps/code_outline/handler.py:24-27,286-310` (inline walk)
  - `apps/repo_map/handler.py:33-36,197-206` (inline walk)
  - `apps/test_selector/handler.py:30-33,169-192` (`_scan_tests`)

## Problem
Nine apps carry their own copy of the same ~30-line source-tree discovery loop:

```python
# apps/code_grep/handler.py:175-190 (code_outline:286-307, repo_map:197-206, …)
excluded = set(_DEFAULT_EXCLUDE_DIRS)
excluded |= _split_names(cfg.get("exclude_dirs"))
for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
    dirnames[:] = sorted((d for d in dirnames if d not in excluded), key=str.lower)
    for name in sorted(filenames, key=str.lower):
        ...
        fp = os.path.join(dirpath, name)
        if not _within(os.path.realpath(fp), root):   # path guard, repeated per app
            continue
```

The default exclude set is copied with drift: `code_grep:33-36` and
`code_outline:24-27` add `__pypackages__`, `repo_map:33-36` adds `.eggs`, and
`call_site_audit:33-36` omits `dist`/`build`. Cap policy has drifted too —
`code_scan:320-360` enforces a limit and monotonic deadline,
`code_grep:185-188`/`code_outline:294-298` stop at `file_cap` before reading,
while `test_coverage_map:215-226`, `repo_map:197-206` and `api_diff:265-271`
still collect the whole tree before any cap. The guard, glob handling,
dedupe and sorted iteration are likewise reimplemented per app.

Existing issues do not cover this bundle: #006 fixes the walk cap for
`file_search` only; #162 fixed the cap-after-walk defect inside the consolidated
`code_scan` only (its builder notes explicitly chose an app-local fix, no
helper); #141 supplies only glob-anchor primitives; #130 only `is_within`;
#120 loads one inline-or-path source; #167 only renders display paths.
`proposals/_lib-requests.md` has requests for `split_list`, `display_path`,
`has_glob_magic`, etc., but none for tree collection. Adding a tenth scanner
today means copying this code and silently inheriting one of its three
different cap/exclude policies.

## Why it matters (vision link)
VISION.md:34 names exactly this failure mode: "missing shared helpers in
`apps/_lib/` that N apps reimplement". VISION.md:12-15 requires extension-only
growth — a new scanner app should be a manifest + handler, not a fork of harness
policy — and VISION.md:24-25 "Lean and fast" is undermined by the three variants
that walk an entire tree before truncating.

## Suggested fix
Gate-owned change (COORDINATION.md:19,24), then app-shaped adoption:
1. Add one helper to `apps/_lib/fs.py` (or a new `apps/_lib/scan.py`):
   `collect_source_paths(root, *, app_config=None, patterns=("*.py",),
   max_files=200, deadline=None) -> (paths, truncated)` with a single
   `DEFAULT_EXCLUDE_DIRS`, per-app `exclude_dirs` merge, glob + `os.walk`
   pruning, `is_within` containment, sorted iteration and dedupe. Enforce the
   cap **during** the walk, never after.
2. Replace the nine local loops with the helper, one app per commit, preserving
   each app's current result shape, caps and truncation flags. Where policies
   currently disagree, keep the app's behavior via arguments rather than
   changing output silently.
3. Per agent.md testing rules: one simulator smoke per touched app (open →
   execute → read context), including an `exclude_dirs` and a capped case;
   observe, don't assert wording. No `core/` edits.

## Builder notes
Fixed on `build/test` (commit `fix: 221-shared-guarded-source-tree-walker`). No `apps/_lib/` edit (gate owns it) and no core / README / BATCH-QUEUE / queues edit. Per COORDINATION.md hard rule 2 a new gate request for `apps/_lib/scan.py::collect_source_paths` was filed in `proposals/_lib-requests.md`, including the canonical `DEFAULT_EXCLUDE_DIRS`, a `base_exclude` override for `call_site_audit`'s narrower set, per-app extras (`__pypackages__`, `.eggs`, hidden dirs), a monotonic `deadline`, mid-walk `max_files` enforcement, path-guard revalidation, sorted/deduped output and the nine consumers. All nine carriers (`code_scan`, `test_coverage_map`, `call_site_audit`, `change_impact`, `api_diff`, `code_grep`, `code_outline`, `repo_map`, `test_selector`) now carry the same `#221` stand-in marker for mechanical replacement; the six that already capped during discovery are unchanged apart from the marker. Three real behavior fixes landed locally: `test_coverage_map._collect_paths` now takes `max_files`, stops inside both the glob and `os.walk` branches and returns a `truncated` flag consumed by `execute_test_coverage_map`; `api_diff._extract_surface` stops the walk at `max_files` (its old collect-then-slice made `truncated` always False); `repo_map._load_disk` stops collecting candidates at `max_files` instead of walking the whole tree before the parse-time cap. Exclude drift was deliberately left as-is and documented for gate rather than changing app output silently. All nine files pass `py_compile`; `python3 tests/sim_observe.py` exit 0 with `OBSERVE SESSION COMPLETE`; `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures (same as baseline). Gate still lands the shared helper and migrates the marked imports.
