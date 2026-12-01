# [P2] 14 apps reimplement the same "read my own tab state" helper via ctx.list_open_tabs

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/answer/handler.py:804-838` — `_row_get()` + `_tab_state()`, reads `params["answer_state"]`
  - `apps/change_brief/handler.py:583` — `state_json`
  - `apps/diagnose/handler.py:163-182` — `_tab_state()`, tuple-unpack variant, `_STATE_KEY`
  - `apps/field_extract/handler.py:458` — `rows_state`
  - `apps/generality_audit/handler.py:664` — `generality_state`
  - `apps/provenance_check/handler.py:543` — `sources_state`
  - `apps/query_reformer/handler.py:459` — `reform_state`
  - `apps/relevance_score/handler.py:388` — `results_state`
  - `apps/search_pool/handler.py:474` — `_tab_pool_state` / `pool_state`
  - `apps/source_appraisal/handler.py:536` — `appraisal_state`
  - `apps/source_compare/handler.py:173` — `_tab_docs_state` / `docs_state`
  - `apps/source_dedup/handler.py:628` — `dedup_state`
  - `apps/source_diversity/handler.py:533` — `sources_state`
  - `apps/temporal_audit/handler.py:605` — `audit_state`
  - Contrast: `proposals/_lib-requests.md:1339-1351` requests a helper that lists **other** tabs' `result`/`error`/`interface_text` for `stage_digest`/`workflow`; done #119 (control apps rescan) and #129 (compose-tab state) cover disjoint shapes. Done #143/#163/#196 filed the raw-SQL access this helper replaced, not the resulting duplication.

## Problem

The fixes for the private-`_svc` raw-SQL issues (#143/#163/#196) taught 14 apps to
read their own persisted tab state back through the sanctioned
`AppHandlerContext.list_open_tabs` accessor. Each app grew its own private copy of
the same ~25-line algorithm:

```python
# apps/answer/handler.py:814-838 (diagnose:163-182 is the same shape)
def _tab_state(ctx, agent_id, tab_label) -> dict:
    if not agent_id:
        return {}
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        rows = []
    for row in (rows or []):
        try:
            app_id = str(_row_get(row, "app_id", "") or "")
            label = str(_row_get(row, "tab_label", "") or "")
            p = json.loads(_row_get(row, "params", None) or "") if ... else {}
        except Exception:
            continue
        if app_id != _APP_ID:
            continue
        if tab_label and label and label != tab_label:
            continue
        if isinstance(p, dict) and isinstance(p.get("answer_state"), dict):
            return p["answer_state"]
    return {}
```

Only `_APP_ID` and the state-param key differ. The copies have already drifted:
`answer` uses a defensive `_row_get()` wrapper, `diagnose` tuple-unpacks with a
single combined predicate, and `change_brief` returns `_as_dict(params.get("state_json"))`
instead of a dict guard. These are three variants of behavior that should be one
contract — the same class of drift that produced the raw-SQL findings in the first
place. `apps/_lib/` currently has no state/tab helper (`fs.py`, `interface.py`,
`output.py`, `path_guard.py` only), and builders may not add one
(COORDINATION.md:5, :24).

## Why it matters (vision link)

`VISION.md:34` names "missing shared helpers in `apps/_lib/` that N apps
reimplement" as a first-class lens; 14 call sites is the highest count of any
currently unfiled duplication. `VISION.md:24-25` adds that this read runs on every
`execute`, so divergent error handling can change what a human observes in the
rebuilt tab. `COORDINATION.md:5` forbids app-to-app imports, which is exactly why
each app copied the helper instead of sharing it.

## Suggested fix

App-shaped; gate owns `apps/_lib/` (COORDINATION.md:19), so a builder run must file
/await a `_lib` request in `proposals/_lib-requests.md` rather than editing it:

1. Gate adds `apps/_lib/state.py::own_tab_state(ctx, agent_id, app_id, tab_label,
   state_key, *, max_tabs=40, row_get=None) -> dict`, parameterized so the
   `answer`/`diagnose`/`change_brief` row-access and empty-state variants collapse
   into one documented contract. Keep it read-only and bounded by the existing
   `max_tabs=40`.
2. The 14 apps import it, delete their local copies and pass their own `_APP_ID`
   and state key. No core edit and no cross-app import.
3. Observe one smoke per touched app through `python -m cli_service.server -s`:
   execute an app, close/reopen its tab (simulating a process restart), and READ
   the rebuilt context to confirm state still round-trips byte-for-byte —
   especially for `answer`, `diagnose` and `change_brief`, whose variants differ.
   Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
