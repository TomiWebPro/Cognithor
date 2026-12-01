# [P2] `_row_get` field accessor copied byte-identically into 7 apps; no shared helper in `apps/_lib/`

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - Byte-identical `_row_get` (7-line body, hash `634db5b152`) in:
    - `apps/answer/handler.py:804`
    - `apps/claim_audit/handler.py:105`
    - `apps/evidence_synth/handler.py:107`
    - `apps/query_reformer/handler.py:449`
    - `apps/research_loop/handler.py:148`
    - `apps/source_appraisal/handler.py:526`
    - `apps/source_dedup/handler.py:618`
  - A second, more elaborate "get one field off a row-like object" variant `_field` is byte-identical in 7 more apps: `apps/api_diff/handler.py:476`, `apps/context_audit/handler.py:83`, `apps/data_profile/handler.py:146`, `apps/edit_plan/handler.py:103`, `apps/handoff_card/handler.py:92`, `apps/launch_decision/handler.py:738`, `apps/regression_proof/handler.py:241`
  - `apps/_lib/` currently exposes only `fs.py`, `interface.py`, `output.py`, `path_guard.py` — there is no `records.py`
  - `COORDINATION.md:19,24` — gate solely owns `apps/_lib/`; missing helpers are filed as requests, never edited by builders

## Problem

Seven independent app directories carry the same private helper for reading one named field from a heterogeneous row object (plain `dict`, `sqlite3.Row`, or arbitrary object):

```python
# apps/answer/handler.py:804 (identical in the 6 other files listed above)
def _row_get(row, key: str, default=None):
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default
```

All seven bodies are byte-identical (verified by hashing the extracted function bodies), and a second `_field` variant of the same idiom is byte-identical across seven more apps — i.e. two copies of this primitive already drift apart, exactly the failure mode `VISION.md` warns about. A natural home (`apps/_lib/records.py`) does not exist. This is not a duplicate of existing helper requests: #448 is a *dotted-path* JSON resolver (traverses nested paths, different contract), #121 is field-cap/dedupe-key, #312 is record-normalization composition, #129 is specifically the compose-tab-state `_field`/`_normalise_tab`/`_find_tab` trio, and #089/#159 cover coercion and tab-authoritative scaffolding. None asks for a plain "read one named field with a default" accessor, and no title in `issues/README.md`'s backlog names `_row_get` or a row/record field accessor.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Here N=7 for the exact body and 14 for the broader idiom, with two variants already diverging. `agent.md:25` — growth is extension-only and apps import `apps/_lib.*`; a primitive this common should be one shared, testable function rather than per-app copies that drift. `COORDINATION.md:24` makes this a gate-owned `_lib` request, not a builder core edit.

## Suggested fix

App-shaped, one session; no `core/` edit.

1. Gate proposal: add `apps/_lib/records.py::row_get(row, key, default=None)` with the verbatim body above, plus a docstring stating the supported row types and the fallback order (`__getitem__` → `.get()` → `default`). Optionally expose the `_field` variant as a second function or a parameterized strictness flag so the two families can converge.
2. Replace the seven local `_row_get` definitions with `from apps._lib.records import row_get` (and update their call sites) in `answer`, `claim_audit`, `evidence_synth`, `query_reformer`, `research_loop`, `source_appraisal`, `source_dedup`. Keep each app's behavior byte-identical; do not change result or interface shapes.
3. Observe, don't assert (agent.md rule 1): exercise each app's real `execute()` through the simulator path (`python -m cli_service.server -s` / `tests/sim_observe.py`) with dict-like and object-like rows and READ the results — the selected fields must be unchanged from before the import swap. Run `tests/sim_observe.py` and read the full output.
4. Leave #129's compose-tab-state `_field` alone unless gate decides to unify both families in the same helper module.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.

