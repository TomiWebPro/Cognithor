# [P2] change_impact `exclude_dirs` param is declared but silently ignored

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/change_impact/manifest.py:19` — `exclude_dirs` declared as a caller
    param with default `.git,__pycache__,venv,.venv,node_modules`
  - `apps/change_impact/handler.py:250` — `_collect_files` builds the excluded
    set from `_DEFAULT_EXCLUDE_DIRS | _str_list(cfg.get("exclude_dirs"))` only;
    it never reads `params`
  - `apps/change_impact/handler.py:492-493` — `execute_change_impact` forwards
    `params.get("paths")` and `cfg` into `_collect_files`, but no params-level
    `exclude_dirs`
  - `apps/change_impact/handler.py:108-119` — `_app_config_from` returns either
    `_app_config` or the admin config; it does not merge individual params into
    cfg, so a caller-supplied `exclude_dirs` reaches neither path

## Problem

The manifest advertises `exclude_dirs` as a per-call parameter, but the handler
reads `exclude_dirs` exclusively from the admin config dict (`cfg`). Every other
declared param (`target`, `kind`, `paths`, `working_dir`, `file_glob`,
`include_tests`, all five caps) is read from `params` with a `cfg` fallback;
`exclude_dirs` is the lone exception. Passing it on an execute is a no-op.

Reproduced on 2026-11-26 with a tmp tree containing `src/mod.py` defining
`process_order` and `fixtures/f.py` calling it (`fixtures` is **not** in
`_DEFAULT_EXCLUDE_DIRS`):

```python
base = dict(target="process_order", working_dir=d, paths=".", include_tests=True)
execute_change_impact(dict(base), {})                         # ref_count=1, files_parsed=2
execute_change_impact(dict(base, exclude_dirs=["fixtures"]), {})  # ref_count=1, files_parsed=2
```

Both runs scan `fixtures/f.py`; the exclusion has no effect. The defect is
invisible with the manifest default because the default value happens to be a
subset of the handler's internal `_DEFAULT_EXCLUDE_DIRS` (`handler.py:30-33`).

## Why it matters (vision link)

`VISION.md:22` requires the human to see exactly what the agent sees — here a
caller believes a directory was excluded and the briefing silently includes it.
`VISION.md:24-25` ("every wasted token ... is paid on EVERY turn") and the lean
mandate are undermined when an agent must spend extra turns discovering that a
declared filter did nothing. It is also a manifest/handler drift: the catalog
advertises a capability the app does not implement.

Existing issues do not cover this: #221 is about duplicating the guarded walker
and its *default* exclude sets across nine apps (its "exclude drift" note is
about differing default sets, deliberately deferred to gate), not about a
manifest-declared caller param that is wired to no read path. The scanner's
`undeclared_config` flag names the opposite direction (cfg read without a
schema entry). No issue names the dead param.

## Suggested fix

App-local, one session, no core or `apps/_lib/` edit:

1. In `execute_change_impact`, read the param and pass it through, e.g. add
   `exclude_dirs` to the `_collect_files` signature and call it with
   `params.get("exclude_dirs", cfg.get("exclude_dirs"))`, matching how
   `include_tests` is handled at `handler.py:469-470`, `:492-493`.
2. Keep the union with `_DEFAULT_EXCLUDE_DIRS` at `handler.py:250` so the
   default-excluded dirs cannot be re-included by a caller.
3. Observe, don't assert: run the reproduction above through the simulator
   (open → execute → read context) and confirm `exclude_dirs=["fixtures"]`
   drops `fixtures/f.py` from `refs` / `files_parsed` while the default run
   still includes it. Run `python3 -m pytest tests/test_apps_change_impact.py -q`
   (baseline: 3 passed).

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.

