# [P2] Twelve apps reimplement the tab-state execute wrapper; two commit state on failure

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/field_extract/handler.py:489-522` — canonical copy; `:504-511` commits only on success ("clean failure semantics")
  - `apps/answer/handler.py:845-882` — `:851-867` extra JSON-string seed; `:871` commits unconditionally
  - `apps/source_appraisal/handler.py:630-657` — `:646` commits unconditionally
  - `apps/change_brief/handler.py:616-645`; `apps/provenance_check/handler.py:574-607`; `apps/query_reformer/handler.py:544-568`; `apps/relevance_score/handler.py:419-452`; `apps/source_compare/handler.py:515-545`; `apps/source_dedup/handler.py:723-748`; `apps/source_diversity/handler.py:564-597`; `apps/temporal_audit/handler.py:636-672`; `apps/search_pool/handler.py:505-540` — the remaining copies
  - `issues/270-shared-own-tab-state-reader-helper.md` (covers only the `_tab_state` read primitive), `issues/240-tab-authoritative-state-truncated-invalid-json.md` (write-side echo serialization), `issues/115-stateful-apps-global-dict-tabs-not-authoritative.md` (established tab-authoritative state)

## Problem

Twelve handlers repeat the same ~30-line `execute()` wrapper: resolve `agent_id` / `tab_label` / config, load state from tab params with a module-`_STATE` fallback, call the pure `execute_*`, pop `_state`, commit to `_STATE`, and, when a tab is open, echo the new state through `_update_tabs`. Seven of them carry the verbatim comment "clean failure semantics".

The copies have already drifted in a way a human can observe:

```python
# apps/field_extract/handler.py:504-511
if result.get("success"):
    _STATE[key] = dict(new_state)
else:
    new_state = dict(state); new_state["has_executed"] = True
    new_state["last_error"] = result.get("error", "")

# apps/answer/handler.py:869-871  and  apps/source_appraisal/handler.py:644-646
result = execute_answer(params, config=config, state=state)
new_state = result.pop("_state", {})
_STATE[key] = dict(new_state)          # unconditional — failed op clobbers state
```

On a failed op, `answer` and `source_appraisal` overwrite the authoritative state and echo it back into the tab, while `field_extract` deliberately preserves it. Other copies add their own predicates (`change_brief` also guards `op != "list"`, `search_pool` also commits on `clear`) or accept a JSON-string seed (`answer`, `temporal_audit`). This is the same class of drift as #240's write-side echo bug, but at the wrapper level.

No issue covers it: #270 requests only the shared *reader* (`_tab_state`), #159/#129 cover scalar `parse_cap`/`agent_key`/`field` helpers, #279 covers an action-summary passthrough, and #240 fixes one serialization symptom in two apps. There is no `apps/_lib/state.py` load/commit helper and no proposal for one. COORDINATION.md:24 forbids audit from editing `_lib/` — the fix must be a proposal for gate.

## Why it matters (vision link)

`VISION.md:34` names "missing shared helpers in `apps/_lib/` that N apps reimplement" directly; `VISION.md:24-25` adds that a divergent wrapper is paid on every execute and rebuilt context, so a failure that silently clobbers state changes what a human observes every turn. `COORDINATION.md:5,24` requires apps to use `apps._lib.*` and routes missing helpers through `proposals/_lib-requests.md`. A shared helper is extension-shaped and touches no frozen `core/`.

## Suggested fix

One session, single-writer respected (`COORDINATION.md:24` — audit cannot edit `apps/_lib/`; gate is the sole editor):

1. File a `REQUEST: apps/_lib/state.py — load_tab_state / commit_tab_state` entry in `proposals/_lib-requests.md`: `load_tab_state(params, ctx, agent_id, state_key, state_map, *, tab_label=None, json_string=False)` and `commit_tab_state(result, params, *, app_id, state_key, new_state, state_map, ok=None, extra_params=None)`.
2. Gate lands the module; the twelve apps swap their local blocks for the two calls, passing their own success predicate, state key and `_update_tabs` shape so no user-facing behavior changes. In particular, `answer`/`source_appraisal` adopt the `ok=` guard so a failed op stops clobbering tab state.
3. Observe, don't assert: for each affected app in `python -m cli_service.server -s`, drive one successful op and one failing op with a labeled tab open, and read the rebuilt context — success persists and echoes state, failure leaves the tab's state byte-identical. Run `tests/sim_observe.py` and read the full output. No core edit.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.

