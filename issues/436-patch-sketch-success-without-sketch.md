# [P2] patch_sketch reports success=True when no sketch was built

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/patch_sketch/manifest.py:29` — output contract: `success` = "True when a diagnosis+source pair produced a sketch (an unready TODO sketch is valid)."
  - `apps/patch_sketch/handler.py:333-362` — `_no_diagnosis_result` returns `success: True` with `sketch: ""`, `hunks: []`, `patch_params: ""`, `ready: False`.
  - `apps/patch_sketch/handler.py:365-368` — `_build_result` calls that branch whenever `not diag["has_diagnosis"]`.
  - `apps/patch_sketch/handler.py:535-543` — `get_action_summary` forwards `past_action_summary` ("(no diagnosis) ready=false"), which is the only honest signal; the `success` flag contradicts it.

## Problem

Calling `execute` with no diagnosis signals (`{}`, or only `{"op":"build"}`) takes
the `not diag["has_diagnosis"]` branch at `handler.py:367` and returns:

```python
{"success": True, "sketch": "", "hunks": [], "repro_params": "<hint>",
 "past_action_summary": "patch_sketch: build -> (no diagnosis) ready=false concerns=0"}
```

No diagnosis+source pair was supplied and no sketch was produced, yet `success`
is `True`. This directly contradicts the manifest contract at `manifest.py:29`.
An agent or orchestrator that gates on `success` will treat the no-op as a
completed build and proceed to `patch_apply` with an empty `patch_params`, or
skip generating a diagnosis because the build "succeeded". The existing
`tests/test_apps_patch_sketch.py:77-90` only covers the *diagnosis present, source
missing* path, which correctly fails, so the divergence is untested.

This is distinct from `issues/261-dangling-app-ids-in-handoffs.md` (that issue
covers the dead `bug_repro` id inside `repro_params`, not the `success` value).

## Why it matters (vision link)

`VISION.md` context is rebuilt every turn and the agent drives the loop from
result flags: a false-positive `success` costs a wrong downstream turn (and the
tokens for it), rather than one cheap error. A tool whose `success` flag means
"nothing happened" is not human-drivable by flag and cannot be trusted in the
simulator rehearsal loop.

## Suggested fix

App-shaped, one session:

1. In `_no_diagnosis_result` (`handler.py:345-362`), set `success: False` and keep
   `repro_params` as the learning hint (or add an explicit `skipped: True`
   outcome if a soft no-op is desired).
2. Align `manifest.py:29` `success` description with the new behavior.
3. Add a test in `tests/test_apps_patch_sketch.py` asserting `execute({})`
   returns `success is False` and an empty `sketch`, alongside the existing
   no-source test.
4. Rehearse in `python -m cli_service.server -s`: execute with empty params and
   confirm the flag is false before any apply handoff appears.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.
