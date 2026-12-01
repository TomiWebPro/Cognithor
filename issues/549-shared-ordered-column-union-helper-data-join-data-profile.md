# [P2] `_columns_of` (ordered column union) copied byte-identically into `data_join` and `data_profile`; no shared records helper

- Status: done
- Area: leverage
- Found: 2026-11-30 by cognithor-audit (issue-finder run)
- App/core paths:
  - `apps/data_join/handler.py:157-163` (`_columns_of`), used at `:199,263,295,304,342,374`
  - `apps/data_profile/handler.py:114-120` (`_columns_of`), used at `:279,326`
  - `apps/_lib/` exposes only `fs.py`, `interface.py`, `output.py`, `path_guard.py` — there is no `records.py`
  - `issues/488-shared-row-field-accessor-helper.md:41-48` proposes a `apps/_lib/records.py::row_get`; #312 proposes record-normalization composition — neither covers an order-preserving column union across a row set
  - `COORDINATION.md:19,24` — gate solely owns `apps/_lib/`; missing helpers are filed as requests, never edited by builders

## Problem

Two data-dep apps carry the same six-line helper verbatim:

```python
# apps/data_join/handler.py:157  ==  apps/data_profile/handler.py:114
def _columns_of(rows: list[dict]) -> list[str]:
    cols = []
    for row in rows:
        for key in row:
            if key not in cols:
                cols.append(key)
    return cols
```

It is the only implementation of this idiom in the tree (`grep -rnE 'if (key|col|k|c) not in (cols|columns)' apps/*/handler.py` returns exactly these two lines). It decides the `columns:` field that reaches the agent's tab in `_set_summaries` (`data_join:199`), `_render_preview` (`data_join:263,295,342,374`), and the profile summary (`data_profile:279,326`), so both apps already depend on the same order-preserving, first-seen-key contract.

This is not a duplicate of #488 (a per-row `row_get` accessor — one field off one row), #312 (record decode/cap composition), #371/#372 (cap enforcement), or #516/#302 (persistence/handoff shape). None asks for an ordered union of keys across a set of rows, and no `## REQUEST:` in `proposals/_lib-requests.md` covers it. Apps cannot import each other (`COORDINATION.md:5`), so the two copies can only converge through a gate-owned helper.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." N=2 with an identical body and a shared output contract that reaches the agent's interface; a future cap/order change must currently be made twice. `COORDINATION.md:24` makes this a `_lib` request rather than a builder edit to gate-owned code.

## Suggested fix

App-shaped, one session; no `core/` edit.

1. File a request in `proposals/_lib-requests.md` to add `apps/_lib/records.py::columns_of(rows: list[dict]) -> list[str]` with the verbatim body above and a docstring fixing the contract: insertion order preserved, first-seen key order across the row set, duplicates skipped. If gate prefers, co-locate it with the `row_get` primitive proposed in #488 in the same new `records.py` module.
2. After gate lands the helper, replace the local definitions in `data_join/handler.py:157-163` and `data_profile/handler.py:114-120` with `from apps._lib.records import columns_of` and update the call sites listed above; keep result, interface, and cap behavior byte-identical.
3. Verify by observation, not assertion (`agent.md:27-42`): drive both apps through `python -m cli_service.server -s` with rows whose keys first appear in different orders, and READ the rendered `columns:` field in both tabs — it must match pre-change output. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
