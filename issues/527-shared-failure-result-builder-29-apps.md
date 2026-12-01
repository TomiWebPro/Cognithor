# [P2] Failure-result construction reimplemented in 29 apps with divergent contracts — no shared helper in `apps/_lib/`

- Status: done
- Area: leverage
- Found: 2026-11-29 by cognithor-audit (issue-finder, run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/api_diff/handler.py:117-136` — `_fail(error, op="", name="")`, raw `error`, inline summary
  - `apps/call_site_audit/handler.py:106` — `_fail(error)`, different signature and field set
  - `apps/claim_audit/handler.py:761-765` — `_fail(mode, op, err, state)`; writes `has_executed/last_mode/last_op/last_error` into `_state`, raw `err`
  - `apps/evidence_synth/handler.py:790-796` — `_fail(mode, op, err, state)`, same state-write shape as claim_audit
  - `apps/research_loop/handler.py:734-742` — `_fail(mode, op, err, state, error_state=False)`; optionally resets state with `_empty_state()`
  - `apps/launch_decision/handler.py:194-199` — `_fail(mode, op, agent_id, error)`; caps error to 300 via `_clean_str`
  - `apps/run_diagnose/handler.py:262-267` — `_fail(mode, op, error)`; caps error to 200 via `_clean`
  - `apps/git/handler.py:109` — `_fail(operation, error, working_dir=None)` — first arg is the operation, not the error
  - `apps/patch_apply/handler.py:125` — `_fail_result(error, dry_run, truncated)` — third naming/shape variant
  - `apps/source_appraisal/handler.py:230-235` vs `apps/source_dedup/handler.py:251-254` — identical `_failed(state, op, err)` signature, but the first **replaces** state with `_empty_state()` and the second **preserves** it
  - `apps/_lib/` — still only `fs.py`, `interface.py`, `output.py`, `path_guard.py`; no failure-result helper (COORDINATION.md:19 — gate is the sole editor)

## Problem

A repo-wide search finds **29** `apps/*/handler.py` files that each define a private failure-result builder (`_fail` / `_failed` / `_fail_result`). The primitive is identical in purpose — produce a bounded, observable `success=False` result dict that survives into tab params and `__past_actions__` — but the contracts have drifted in four independent dimensions:

1. **Signature.** The first positional argument means `error` (`api_diff:117`, `call_site_audit:106`, `change_impact:159`, `code_grep:197`, `flaky_detector:90`), `mode` (`claim_audit:761`, `evidence_synth:790`, `research_loop:734`, `run_diagnose:262`), `operation` (`git:109`), or `state` (`source_appraisal:230`, `source_dedup:251`). There is no common callable shape.

2. **Error width.** Only two of the 29 cap the error before persisting it:
   ```python
   # apps/launch_decision/handler.py:197
   res["error"] = _clean_str(error, 300)
   # apps/run_diagnose/handler.py:265
   r['error'] = _clean(error, 200)
   ```
   The rest inject it verbatim — `api_diff:122` (`"error": error`), `claim_audit:765` (`"error": err`), `evidence_synth:795`, `research_loop:739` — into results that are stored in tab params and re-rendered on every context rebuild.

3. **Failure state.** `source_appraisal` and `source_dedup` expose the same `_failed(state, op, err)` name but disagree on the contract:
   ```python
   # apps/source_appraisal/handler.py:231-235
   fresh = _empty_state()
   fresh.update({"has_executed": True, "last_op": op, "last_error": err,
                 "docs": dict((state.get("docs") or {})), "count": ...})
   # apps/source_dedup/handler.py:252-253
   state = dict(state)
   state.update({"has_executed": True, "last_op": op, "last_error": err})
   ```
   `research_loop:735-736` adds a fifth variant — a flag that can wipe state entirely.

4. **Summary / `truncated` flag.** Some builders set `past_action_summary` inline (`api_diff:135`, `claim_audit:764`, `evidence_synth:795`, `research_loop:738`, `launch_decision:198`); others omit it and fall through to the `get_action_summary()` fallback. The `truncated` field is present in 25 of the 29 families and absent in the rest, so a consumer cannot uniformly tell whether a failed result was capped.

The duplication is invisible to the existing leverage work: #279 covers only the `get_action_summary()` *prologue*, #321 only the shared `error_line()` renderer, #327 only the `" (truncated)"` suffix, and #299 the stalled request pipeline. None names result-dict construction. As a result, every new app invents its own failure shape, and the divergence is already observable in persisted state and human-visible summaries.

## Why it matters (vision link)

VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement"; N=29 here. COORDINATION.md:5 — apps may import only `AppHandler` + `apps._lib.*`, so this primitive has no sanctioned home except `_lib/`. COORDINATION.md:19 makes the gate the sole editor. VISION.md:24-25 — because failures are persisted into tab params and re-rendered, an uncapped error is paid on EVERY turn; the two cap sites prove the family already knows this but the other 27 do not. VISION.md:22-23 — a human stepping through the simulator should see one consistent failure contract, not 29.

## Suggested fix

1. Gate (sole `_lib/` editor) adds `apps/_lib/results.py::failure_result(app_id, error, defaults=None, *, max_chars=None, state=None, summary=None) -> dict`: one canonical way to build a bounded failed result, with the cap, `truncated` flag, summary and optional state snapshot handled in one place while `defaults` preserves each app's field schema.
2. A builder run migrates the 29 private builders to thin wrappers around it, preserving each app's exact rendered field names and summary text so observation output is byte-identical. Use the existing `#299` import-swap pattern; do not edit `core/`.
3. Verify by observation (`python -m cli_service.server -s`, one smoke per touched app): force a failure in two migrated apps plus an untouched control app, and confirm the rendered `__past_actions__` line, `truncated` flag and saved tab params are unchanged.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
