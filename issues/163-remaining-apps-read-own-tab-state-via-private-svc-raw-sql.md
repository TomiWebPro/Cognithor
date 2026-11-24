# [P2] Sixteen newer apps still read their own tab state via private core `_svc` raw SQL on frozen `agent_open_apps` (follow-up to #143)

- Status: done
- Area: vision
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/capability_match/handler.py:569`, `apps/claim_cluster/handler.py:560`, `apps/context_audit/handler.py:100`, `apps/contract_ledger/handler.py:574`, `apps/dead_symbol_scan/handler.py:556`, `apps/dup_code_scan/handler.py:520`, `apps/edit_plan/handler.py:159`, `apps/evidence_saturation/handler.py:431`, `apps/evidence_sufficiency/handler.py:493`, `apps/failure_recovery/handler.py:552`, `apps/goal_gate/handler.py:584`, `apps/plan_policy_gate/handler.py:648`, `apps/regression_proof/handler.py:287`, `apps/run_checkpoint/handler.py:568`, `apps/sast_scan/handler.py:543`, `apps/step_check/handler.py:603`
  - `core/app/app_manager.py:113-127` (`AppHandlerContext` exposes only `get_app_config`)
  - `core/app/app_manager.py:448` (`list_open_apps` lives on `AppTabManager`, never injected)
  - `apps_service/database.py` (injected `AgentAppManager` has no `list_open_apps`)

## Problem
Sixteen apps recover their own tab state through the private
`ctx._agent_app_mgr._svc.query(...)` handle with hardcoded SQL against the
frozen core `agent_open_apps` table:

```python
# representative: apps/evidence_saturation/handler.py:427-431
mgr = getattr(ctx, "_agent_app_mgr", None)
finder = getattr(mgr, "list_open_apps", None)   # does NOT exist on AgentAppManager
if callable(finder):
    rows = finder(agent_id)
if rows is None:                                # always taken in this tree
    query = getattr(getattr(mgr, "_svc", None), "query", None)
    rows = query(
        "SELECT app_id, tab_label, params FROM agent_open_apps "
        "WHERE agent_id = ? ORDER BY opened_at LIMIT ?", (agent_id, 40))
```

The "public" branch is dead: `AppHandlerContext` exposes only `get_app_config`
(and the raw `_agent_app_mgr`), and the injected `AgentAppManager` has no
`list_open_apps`. All three stacks (`api_service`, `sim_agent_service`,
`cli_service`) inject `AgentAppManager`, so every read of an app's own state
goes through private `_svc` + frozen-core SQL. `context_audit:100` also selects
`interface_text`; `goal_gate:584` hardcodes `AND app_id = 'goal_gate'`.

This is a **follow-up to, not a duplicate of, open #143**. #143 files the same
pattern but enumerates a fully **disjoint** 15-app set (grounding_check,
api_diff, branch_gate, evidence_passage, field_extract, handoff_card,
loop_control, metric_reconcile, provenance_check, relevance_score, scope_guard,
search_pool, source_compare, source_diversity, stage_digest) and was found
2026-11-18 04:21 — 15 of the 16 apps above were added later that day (between
04:33 and 16:03), so #143 could not have enumerated them. None of these 16 apps
is named in any issue. A builder resolving #143 alone would leave all 16 still
reaching into frozen-core internals.

## Why it matters (vision link)
VISION.md:12-15 "Growth is extension-only ... `core/` ... frozen — if a
capability seems to need a core change, the app design is wrong"; VISION.md:35-36
and agent.md harness-diff rule 6 — a human driving `python main.py -s` has no
canonical way to seed/inspect this private-handle path.

## Suggested fix
Same root fix as #143 (gate owns `core/`): give `AppHandlerContext` a controlled
read accessor — e.g. `list_open_tabs(agent_id)` / `get_tab_state(tab_label)` —
delegating to `AppTabManager.list_open_apps`. In the **same pass**, migrate all
16 apps above (in addition to #143's 15) by deleting each `_svc`/raw-SQL
fallback and routing the "public" branch through the new accessor, keeping
result shapes identical. Observe via `python main.py -s` that add→list→restart
yields the same state with no private `_svc` access.

## Builder notes
Fixed on `build/test` (commit subject: `fix: 163-own-tab-state-via-context-accessor`).

Added the controlled read accessor the issue asks for:
`AppHandlerContext(app_tab_mgr=...)` now exposes
`list_open_tabs(agent_id, max_tabs=None)`, delegating to the canonical
`AppTabManager.list_open_apps` and returning plain dicts with the same
field names as `AgentOpenAppRecord` (dict-or-record consumers already handle
both). `AppTabManager.scan_app_handlers` wires itself in when building each
handler context, so every app gets the accessor in all three stacks. Per the
run's hard rule, core was edited only in the same run as this Status flip.

Live-tree audit: of the 16 apps named here, only `context_audit`, `edit_plan`
and `regression_proof` still exist (the rest were removed by earlier gate SPEC
merges). Those three were migrated off the private `_svc` / hardcoded
`agent_open_apps` SQL: their own-tab readers now call `ctx.list_open_tabs(...)`
as the single read path, with the dead `list_open_apps` public branch and the
`_svc.query` fallback deleted. Result shapes are unchanged
(`context_audit` still gets `interface_text` for its `chars` count). No
`apps/_lib/` edit was made; `api_service/`, `endpoint/`, `README.md`,
`BATCH-QUEUE.md`, `queues/` untouched. This is disjoint from open #143
(different app set); #143's live carriers remain for that issue.

Verification: `python3 -m py_compile` on all four changed files passed;
a focused simulator smoke confirmed `list_open_tabs` returns the agent's own
tab and that all three migrated helpers see it (`context_audit` 1 hit,
`edit_plan` 1 hit, `regression_proof` 1 hit). `python3 tests/sim_observe.py`
exit 0 with `OBSERVE SESSION COMPLETE` (full output read, 1424 lines — same
shape as baseline). `python3 -m pytest tests/test_core_command_set_parity.py
tests/test_apps_file_search.py -q` → 21 passed, no new failures (baseline was
21 passed).
