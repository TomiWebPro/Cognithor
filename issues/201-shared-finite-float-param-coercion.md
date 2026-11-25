# [P2] Eleven apps reimplement finite-float param coercion; no helper in `apps/_lib/`

- Status: done
- Area: leverage
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/claim_audit/handler.py:56-63` (canonical `_float(v, d, lo, hi)`)
  - `apps/evidence_synth/handler.py:58-65` — byte-identical
  - `apps/research_loop/handler.py:79-86` — byte-identical
  - `apps/run_compose/handler.py:23-30` (`_clamp_float`, same NaN/±inf guard)
  - `apps/diagnose/handler.py:101-104` — same shape, **already drifted: no finite guard**
  - `apps/source_appraisal/handler.py:109-118` (`_parse_float` → `(value, ok)`)
  - `apps/relevance_score/handler.py:65-75` (`_parse_threshold` → `(value, error)`, `[0,1]`)
  - `apps/source_compare/handler.py:77-87` — byte-identical to `relevance_score`
  - `apps/source_diversity/handler.py:97-107` (`_parse_threshold` → `value|None`)
  - `apps/provenance_check/handler.py:86-96` — byte-identical to `source_diversity`
  - `apps/source_dedup/handler.py:109-118` (`_parse_threshold` → `(value, ok)`)

## Problem
Eleven apps independently implement the same non-trivial primitive: parse a model-supplied numeric param, fall back to a default on non-numeric input, reject NaN/±inf, and clamp to `[lo, hi]`:

```python
# apps/claim_audit/handler.py:56-63 (canonical form)
def _float(v, d, lo, hi):
    try:
        f = float(v)
    except (TypeError, ValueError):
        f = float(d)
    if f != f or math.isinf(f):          # NaN / ±inf guard
        f = float(d)
    return max(lo, min(hi, f))           # clamp to [lo, hi]
```

The threshold variants (`relevance_score`, `source_compare`, `source_diversity`, `provenance_check`, `source_dedup`) are the same core specialised to `[0,1]`, differing only in return shape. Apps may not import each other (`COORDINATION.md:5`), so every copy is independent — and they have **already diverged**: `apps/diagnose/handler.py:101-104` omits the `NaN`/`±inf` guard entirely:

```python
def _float(v, d, lo, hi):
    try: f = float(v)
    except (TypeError, ValueError): f = float(d)
    return max(lo, min(hi, f))           # NaN survives: max/min with NaN is order-dependent
```

`source_dedup` uses a different bound than its byte-identical siblings. A model-supplied `"NaN"` therefore produces different behaviour in `diagnose` than in the ten other apps.

No helper in `apps/_lib/` covers this. The related pending `coerce_int` request (#089, int-only, no finite guard) is not a substitute, and `apps/_lib/` currently has `output.py`, `fs.py`, `interface.py`, `path_guard.py` — no numeric-param module.

## Why it matters (vision link)
`COORDINATION.md:5`: "Apps import only `core.app.app_manager.AppHandler` + `apps._lib.*`, never each other." `VISION.md:34`: "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Divergent coercion is not just duplication — it is silent behaviour drift between apps driven by the same model output.

## Suggested fix
App-shaped, gate-owned fix (write `proposals/_lib-requests.md`; gate owns `apps/_lib/` per `COORDINATION.md:24`):
1. Request `apps/_lib/params.py::coerce_float(value, default, lo, hi, *, clamp=True, error=False)` implementing the canonical `claim_audit` body: `float()` with `(TypeError, ValueError)` fallback, explicit NaN/`±inf` rejection, and `[lo, hi]` clamp; optional `(value, ok)` / `(value, error)` return for the threshold apps.
2. Gate adds the helper; then each of the 11 apps replaces its local `_float`/`_clamp_float`/`_parse_float`/`_parse_threshold` with an import from `apps/_lib/params.py`, preserving each app's current return shape and bounds.
3. Give `diagnose` the finite-value guard it lost, so `"NaN"`/`"Infinity"` params fall back to the default like everywhere else.
4. Observe via `python -m cli_service.server -s` / `tests/sim_observe.py` that threshold params still round-trip in the threshold apps and that `diagnose` no longer accepts NaN.

## Builder notes
Fixed on `build/test` (commit `fix: 201 shared finite-float coercion`). No `apps/_lib/` edit (gate owns it) and no core / README / BATCH-QUEUE / queues edit — per COORDINATION.md hard rule 2 the gate request for `apps/_lib/params.py::coerce_float` was already filed in `proposals/_lib-requests.md` and this run appended a "Local action" section. All eleven carriers (`claim_audit`, `evidence_synth`, `research_loop`, `run_compose`, `diagnose`, `source_appraisal`, `relevance_score`, `source_compare`, `source_diversity`, `provenance_check`, `source_dedup`) now carry the same `#201` stand-in marker so gate can swap each block for one import; return shapes and bounds are untouched, so gate must preserve them. The actual drift is fixed: `diagnose._float` had dropped the NaN/±inf guard (a model-supplied `"NaN"` survived `max/min` there while the other ten apps fell back to the default); it now imports `math` and applies `if f != f or math.isinf(f): f = float(d)`, byte-for-byte the canonical guard used by `claim_audit`/`evidence_synth`/`research_loop`. No behaviour change in the other ten apps. All eleven files pass `py_compile`; `python3 tests/sim_observe.py` exit 0; `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures. Gate still lands the shared helper and migrates the marked imports.

