# [P2] Eleven apps reimplement `(value, error)` JSON-list coercion with drifted semantics; not covered by done #122

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/answer/handler.py:106-117`, `apps/diagnose/handler.py:127-135`
  - `apps/claim_audit/handler.py:66-75`, `apps/evidence_synth/handler.py:67-76`, `apps/research_loop/handler.py:91-100`, `apps/source_appraisal/handler.py:122-134`, `apps/source_dedup/handler.py:123-135`
  - `apps/generality_audit/handler.py:157-170`, `apps/temporal_audit/handler.py:124-137`
  - `apps/plan_validate/handler.py:87`, `apps/run_compose/handler.py:132`
  - `issues/122-shared-json-list-param-coercion-helpers.md` (done; different contract)

## Problem

Eleven handlers define a local `_as_list(raw)` (some with a `label` arg) that
returns a **`(list_or_None, error_string)` tuple** — a distinct contract from
the single-value `as_dict`/`as_list` helper proposed in done #122. The copies
have already drifted on observable behavior:

```python
# apps/answer/handler.py:106 — empty -> ([], ""), bad JSON -> (None, err)
def _as_list(raw, label: str):
    if raw is None or raw == "":
        return [], ""
    ...
        return None, f"{label} must be a valid JSON array"

# apps/claim_audit/handler.py:66 — bad JSON -> ([], "value must be a valid JSON list")
def _as_list(raw):
    if raw in (None, ""):
        return [], ""
    ...
    return (data, "") if isinstance(data, list) else ([], "value must be a valid JSON list")

# apps/generality_audit/handler.py:157 and temporal_audit:124 — empty -> (None, "")
def _as_list(raw):
    if raw in (None, ""):
        return None, ""
    ...
    if not isinstance(data, list):
        return None, "must be a valid JSON array of objects"
```

- Absent/empty input yields `[]` in `answer`/`claim_audit`/`evidence_synth` but `None` in `generality_audit`/`temporal_audit`.
- Malformed JSON yields `None` in `answer`/`diagnose` but `[]` in `claim_audit`/`evidence_synth` and the other five copies.
- Error text varies three ways (`"{label} must be a valid JSON array"`, `"value must be a valid JSON list"`, `"must be a valid JSON array of objects"`).

Each is called 2-14 times per handler, so a coercion-policy fix must be applied
eleven times and cannot be enforced consistently.

## Why it matters (vision link)

VISION.md:34 — leverage: shared helpers in `apps/_lib/` that N apps
reimplement. Done #122 explicitly scoped only the single-value
`_parse_obj`/`_parse_list` coercion and noted the diverged `(value, error)`
callers were *not* normalized; its builder notes filed only the single-value
API in `proposals/_lib-requests.md`. This tuple-returning contract is still
unowned and has already drifted, changing what apps report for the same
malformed model input.

## Suggested fix

Gate adds `apps/_lib/params.py::as_list_result(raw, label="value") -> (list | None, str)`
with one documented policy (recommended: empty -> `([], "")`, malformed/non-list
-> `(None, "<label> must be a valid JSON array")`) and an optional `label`
parameter to preserve distinct error text. Migrate the eleven handlers to
import it and delete their local `_as_list` copies; keep each caller's current
downstream handling of the returned `None`/`[]` so results do not change
unintentionally — where a caller's policy differs, preserve it via the label
arg or leave a documented exception. Observe one smoke per touched app with a
native list, a JSON-string list, and malformed-string params. Gate is sole
editor of `apps/_lib/`.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.

