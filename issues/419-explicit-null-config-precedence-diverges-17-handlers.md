# [P2] Explicit `null` config precedence diverges across 17 handlers — configured caps silently revert to built-in defaults

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - Majority pattern `params.get(k, cfg.get(k, default))` (key absent only):
    `apps/api_diff/handler.py:539-544`, `apps/call_site_audit/handler.py:259-261`, `apps/change_impact/handler.py:460-470`, `apps/code_gate/handler.py:800-803`, `apps/code_scan/handler.py:1019-1022`, `apps/edit_plan/handler.py:373-381`, `apps/flaky_detector/handler.py:281-286`, `apps/patch_sketch/handler.py:377-383`, `apps/regression_proof/handler.py:371-379`, `apps/repo_map/handler.py:765-772`, `apps/test_coverage_map/handler.py`, `apps/test_scaffold/handler.py`, `apps/test_selector/handler.py`, `apps/toolchain_probe/handler.py`
  - Minority pattern `if params.get(k) is None: use cfg` (key absent **or null**):
    `apps/launch_decision/handler.py:786-793`, `apps/plan_rehearsal/handler.py:707-714`, `apps/run_diagnose/handler.py:836-845`
  - Coercers turn the resulting `None` back into the built-in default: e.g. `apps/api_diff/handler.py:43-48` `_coerce_int(None, default, lo, hi)` → `default`
  - `apps/_lib/` has no config/params resolver; `issues/104-shared-app-config-resolver-helper.md` only resolves the config *dict* (done), and `issues/299-shared-lib-helper-pipeline-stalled-zero-landed.md` is the stalled-pipeline meta-issue. Neither covers param→config→default precedence.

## Problem

Two incompatible policies for the same three-way resolution already exist in the app fleet.

```python
# apps/api_diff/handler.py:539 — config consulted only when key is ABSENT
max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 100)), 100, 1, _MAX_FILES)
```

```python
# apps/run_diagnose/handler.py:838-845 — config consulted when key is absent OR null
rc = _clamp(p.get('max_rows'), 20, 1, 60)
cfg = p.get('_app_config') if isinstance(p.get('_app_config'), dict) else {}
if p.get('max_rows') is None:
    rc = _clamp(cfg.get('max_rows'), 20, 1, 60)
```

A model that emits `{"max_rows": null}` (common when filling a fixed command template) gets the agent owner's configured cap in `run_diagnose` / `launch_decision` / `plan_rehearsal`, but silently gets the hardcoded built-in default in the other 14 apps — the configured value is discarded. The same split applies to string and bool caps (`severity_floor`, `include_tests`, `treat_error`).

This is not a duplicate of #104 (config dict lookup), #089 (coercion), or the per-app "undeclared config key" family (#366/#369/#384/#391/#397/#401/#402): those ask for a helper or a schema declaration, while here the helper exists locally everywhere but the *policy* has already forked.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." This is the most-repeated app-shaped primitive left unowned, and it has already produced a behavior fork. `VISION.md:25` — context is rebuilt every turn, so an inconsistent cap changes what a human sees every turn. `VISION.md:22-23` — a human can drive the split through `python -m cli_service.server -s`: set a per-agent config cap, then send the same command with `"max_rows": null` to one app from each group and compare the rendered preview. `COORDINATION.md:5` forbids app-to-app imports, so each new app re-picks a policy and the fork widens.

## Suggested fix

App-shaped and local — do **not** depend on the stalled `_lib` pipeline (#299), and do not edit `apps/_lib/`:

1. Pick one documented policy. Prefer "explicit `null` means absent → fall back to per-agent config then built-in default": a model emitting `null` must not bypass an agent owner's safety cap.
2. Apply one tiny local resolver per app (e.g. `_cfg_val(params, cfg, key, default)` returning `default` for a missing/**None** param else the param) at the refs above. If 17 files are too many for one session, do the three Pattern-B apps plus the highest-traffic Pattern-A app (`code_scan`) and record the remaining list in the builder notes.
3. Do not add a `_lib` request in this issue; if the fleet later agrees on a single resolver, that is a separate gate-owned migration.
4. Observe one smoke per touched app: with `_app_config` setting `max_rows`/`max_chars`, send both an absent key and an explicit `null` and confirm the rendered result matches the chosen policy. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

