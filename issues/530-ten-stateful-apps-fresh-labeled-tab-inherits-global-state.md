# [P1] Ten converted stateful apps keep an unguarded agent-global `_STATE` fallback — a fresh labeled tab inherits another tab's state

- Status: done
- Area: vision
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/change_brief/handler.py:624-626`
  - `apps/field_extract/handler.py:498-499`
  - `apps/provenance_check/handler.py:583-584`
  - `apps/query_reformer/handler.py:555-556`
  - `apps/relevance_score/handler.py:428-429`
  - `apps/source_appraisal/handler.py:641-642`
  - `apps/source_dedup/handler.py:734-735`
  - `apps/source_diversity/handler.py:573-574`
  - `apps/temporal_audit/handler.py:653-654`
  - `apps/claim_audit/handler.py:877-880`
  - `_agent_key()` in each (e.g. `apps/change_brief/handler.py:67-69`) returns `str(agent_id)` only — the global bucket is agent-scoped, not tab-scoped
  - Contrast, correctly guarded: `apps/answer/handler.py:862-867`, `apps/research_loop/handler.py:851-852`, `apps/evidence_synth/handler.py:894-895`, `apps/diagnose/handler.py:958-959`, `apps/run_diagnose/handler.py:252-256`
  - `issues/515-run-compose-global-state-shadows-tab-state.md` — same defect class but scoped to `run_compose` only

## Problem

These apps were converted to read state from their own labeled tab (issues #115 / #240), but the conversion left the module-global `_STATE` fallback reachable whenever the tab exists yet has never echoed state. `_tab_state()` deliberately returns `{}` for a fresh / un-echoed tab, and the unguarded `if not state` then falls through to the agent-wide global, which every other tab of the same app for that agent has written.

```python
# apps/change_brief/handler.py:620-626 (the other nine are identical in shape)
state = _as_dict(params.get("state_json"))
if not state:
    state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
if not state:                       # <-- missing "and not tab_label"
    state = _STATE.get(key, {})     # key == agent_id only -> another tab's state
```

The converted apps guard the same fallback with `if not state and not tab_label` and an explicit comment (e.g. `apps/answer/handler.py:862-866`: "with a real tab open, a tab that never echoed answer_state must read as EMPTY, not inherit another tab's registry via the agent-scoped _STATE key").

Observed on a stubbed `ctx.list_open_tabs` returning one `change_brief` tab labeled `B` with empty params, with `_STATE["agent-x"] = {"briefs": {"FROM_OTHER_TAB": ...}}`: `execute({"op":"list","_tab_label":"B"})` returns `briefs = [{'name': 'FROM_OTHER_TAB', 'verdict': 'ready'}]`. The fresh tab B, which never echoed any state, inherited tab A's state; each subsequent labeled execute also rewrites B's tab params via `_update_tabs`, so the corruption persists in the authoritative tab. A human driving `python -m cli_service.server -s` who opens tab A, builds a brief/ranking/claim set, then opens a fresh tab B gets B's result computed from A's state — invisible until a verdict looks "wrong." The tab interface renders B's copy as if it were B's own state, so the agent's world (tabs) and the compute input disagree.

This is the same defect class as open #515, but #515 is scoped to `run_compose` alone and explicitly names no other app; its suggested fix even prescribes this exact missing guard. These ten converted apps were never given it.

## Why it matters (vision link)

VISION.md:35-36 — "Vision breaks: ... anything a human can't observe via the simulator." VISION.md:3-4 — "An agent's whole world is its open tabs; every turn the world is rebuilt from `generate_interface()`." agent.md:20 — "State is tabs, not transcript... render live state in `generate_interface()`." When a fresh tab silently computes from another tab's global state, tab state is no longer authoritative and the simulator cannot faithfully reproduce the agent's world.

## Suggested fix

App-shaped, zero core edits: in all ten `execute()` methods change the fallback guard to `if not state and not tab_label: state = _STATE.get(key, {})` — exactly the #115 / #240 pattern already in `answer:866`, `research_loop:852`, `evidence_synth:895`, `diagnose:958`. Keep `_STATE` only for tab-less / offline callers; continue echoing the dict into `_update_tabs`. Verify by observation (agent.md rule 1): in the simulator, open two labeled tabs per app with different state and confirm each `show` / `list` reflects only its own tab and a fresh tab B reads empty, then confirm the rebuilt context matches.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
