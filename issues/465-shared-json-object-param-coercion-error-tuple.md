# [P2] `(dict, error)` JSON-object param coercion duplicated in 4 apps; open #272 covers only the list contract

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/claim_audit/handler.py:76-85` (`_as_obj`), call sites `:94`, `:101`, `:518`, `:826`
  - `apps/evidence_synth/handler.py:77-86` (`_as_obj`), call sites `:95`, `:102`, `:860`
  - `apps/research_loop/handler.py:103-112` (`_as_obj`), call sites `:125`, `:130`, `:323`, `:800`
  - `apps/source_appraisal/handler.py:137-149` (`_as_obj`), call sites `:466`, `:568`
  - `apps/_lib/` — contains only `__init__.py`, `fs.py`, `interface.py`, `output.py`, `path_guard.py`: **no object-coercion helper**; `params.py` exists only as a *request* in `proposals/_lib-requests.md`
  - `issues/272-shared-json-list-param-coercion-error-tuple.md` (open) — covers the `(list | None, error)` contract only; `issues/122-shared-json-list-param-coercion-helpers.md` (done) proposed single-value `as_dict`/`as_list` with **no error string**

## Problem

Four stateful apps define a local `_as_obj(raw)` that returns a `({dict}, {error})` tuple — accepting a native dict or a JSON string, rejecting non-dicts, and surfacing a specific error string the agent sees on malformed input. Three copies are byte-identical; the fourth has already drifted in shape:

```python
# apps/claim_audit/handler.py:76 (== evidence_synth:77, research_loop:103)
def _as_obj(raw):
    if raw in (None, ""):
        return {}, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return {}, "value must be a valid JSON object"
    return (data, "") if isinstance(data, dict) else ({}, "value must be a JSON object")

# apps/research_loop/handler.py:103 — already drifted on the empty check
    if raw is None or raw == "":

# apps/source_appraisal/handler.py:137 — already drifted on shape (early return + docstring)
    """Return (data, error) — accept a native dict or a JSON string."""
    ...
    if not isinstance(data, dict):
        return {}, "value must be a JSON object"
    return data, ""
```

The callers feed it `state_json` (tab-authoritative state), `opts_json`, `aliases`, `assumed_scope` and `reasoning` — so the hard-coded error strings (`"value must be a valid JSON object"` vs `"value must be a JSON object"`) are part of what the model observes. There are ~13 call sites across the four handlers.

This is a real coercion primitive, not a display helper, and it is unowned: `COORDINATION.md:5` forbids apps importing each other, so any policy change (accept a JSON list, change the empty-input default, tighten the error text, handle `bool`/`int` inputs) must be edited four times. The #240 fix already touched `_as_obj` in two of these apps and left the duplication intact.

## Why it matters (vision link)

VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Open #272 explicitly scoped the `(list, error)` contract and names only list carriers; done #122 scoped single-value `as_dict`/`as_list` with **no error string**, and its builder notes deliberately excluded error-tuple callers. Migrating these four callers to `as_list_result` would be type-incorrect (they need `{}`, not `[]`/`None`), and done #122 cannot reproduce the observable error strings. Open #312 (`normalize_records`) composes lists of records and does not coerce a single object param; #448 operates on already-decoded objects. No open issue or `proposals/_lib-requests.md` entry requests an object/error-tuple coercer. This is the direct object-shaped sibling of the queued `as_list_result` and belongs in the same gate-owned module.

## Suggested fix

1. File the request in `proposals/_lib-requests.md` (builders must NOT edit `apps/_lib/` — `COORDINATION.md:24`); gate adds `apps/_lib/params.py::as_obj_result(raw, *, label: str = "value") -> (dict, str)` with one documented policy: absent/empty → `({}, "")`; malformed JSON → `({}, f"{label} must be a valid JSON object")`; non-dict → `({}, f"{label} must be a JSON object")`.
2. Migrate the four apps to `from apps._lib.params import as_obj_result as _as_obj` and delete their local copies. Keep all 13 call sites and rendered output byte-identical; the optional `label` arg preserves distinct error text if any caller needs it.
3. Observe, don't assert (`agent.md` rule 1): one smoke per touched app through `tests/sim_observe.py` with a native dict, a JSON-string dict, an empty param and a malformed string — confirm the rendered error lines are unchanged.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
