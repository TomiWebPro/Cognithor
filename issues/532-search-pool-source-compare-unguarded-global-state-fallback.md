# [P1] `search_pool` and `source_compare` keep agent-global state fallbacks — a fresh labeled tab inherits another tab's state

- Status: done
- Area: vision
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/search_pool/handler.py:45` — `_POOLS: dict[str, dict] = {}` (module-global fallback)
  - `apps/search_pool/handler.py:48-49` — `_agent_key()` returns `str(agent_id)` only; the bucket is agent-scoped, not tab-scoped
  - `apps/search_pool/handler.py:474-497` — `_tab_pool_state()` reads this app's own tab via `ctx.list_open_tabs()` and returns `{}` for a fresh/un-echoed tab
  - `apps/search_pool/handler.py:511-515` — `state = params.get("pool_state") … if not state: state = _tab_pool_state(...); if not state: state = _POOLS.get(key, {})` (missing `and not tab_label`)
  - `apps/search_pool/handler.py:523` — `_POOLS[key] = new_state` (every successful tab writes the shared bucket)
  - `apps/search_pool/handler.py:527-541` — the inherited state is echoed back into the labeled tab's authoritative `params` via `_update_tabs`
  - `apps/source_compare/handler.py:62` — `_DOCS: dict[str, dict] = {}`
  - `apps/source_compare/handler.py:65-66` — agent-only `_agent_key()`
  - `apps/source_compare/handler.py:173-200` — `_tab_docs_state()` returns `{}` for a fresh tab
  - `apps/source_compare/handler.py:521-525` — unguarded `if not state: state = _DOCS.get(key, {})`
  - `apps/source_compare/handler.py:533,537-545` — global write and echo into the labeled tab
  - Contrast, correctly guarded: `apps/answer/handler.py:866`, `apps/research_loop/handler.py:850`, `apps/evidence_synth/handler.py:896`, `apps/diagnose/handler.py:958` (`if not state and not tab_label`)
  - `issues/530-ten-stateful-apps-fresh-labeled-tab-inherits-global-state.md` — same defect class, but names exactly ten *other* apps

## Problem

Both apps were converted to read their state back from their own labeled tab
(#115/#240), but each left the agent-global fallback reachable whenever the tab
exists and has never echoed state:

```python
# apps/search_pool/handler.py:511-515
state = params.get("pool_state")
if not isinstance(state, dict) or not state:
    state = _tab_pool_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
if not state:                       # <-- missing "and not tab_label"
    state = _POOLS.get(key, {})     # key == agent_id only -> another tab's state
```

`source_compare:521-525` is identical in shape with `_DOCS`/`docs_state`.
`_tab_pool_state()`/`_tab_docs_state()` deliberately return `{}` for a fresh
tab, so the second `if not state` falls through to a bucket that *every other
tab of the same app for the same agent* has written.

Observed read-only on this checkout with a stubbed `ctx.list_open_tabs`
returning one fresh tab `B` with empty `params` and the global pre-seeded from
tab `A`:

```
search_pool.execute({"op":"list","_tab_label":"B","agent_id":"agent-y"})
  -> sources=[{'url': 'https://FROM_OTHER_TAB', 'query': 'q'}]
  -> writes that inherited pool_state into tab B via _update_tabs
source_compare.execute({"op":"list","_tab_label":"B","agent_id":"agent-y"})
  -> docs=[{'doc_id':'sentinel_doc', ...}]
  -> writes A's docs_state into tab B via _update_tabs
```

A human driving `python -m cli_service.server -s` who opens tab A, builds a
pool/doc set, then opens a fresh tab B sees B's world silently populated from
A. Because the inherited state is persisted into B's tab params, the tab
renders the borrowed data as if it were B's own — the agent's world (tabs) and
the compute input disagree, and the corruption is durable.

Not a duplicate of #530: that open issue files this exact defect class but its
path list names `change_brief`, `field_extract`, `provenance_check`,
`query_reformer`, `relevance_score`, `source_appraisal`, `source_dedup`,
`source_diversity`, `temporal_audit` and `claim_audit` — neither `search_pool`
nor `source_compare` appears anywhere in it, and its suggested fix touches only
those ten. This is the same disjoint-app-set precedent as #163 vs #143. #240
(done) cites `search_pool:540` only as an example of *correct* object-shaped
state storage and fixed `evidence_synth`/`research_loop`, not these two apps;
#270/#287 name these handlers for shared-helper/execute-wrapper work, not this
inheritance symptom.

## Why it matters (vision link)

VISION.md:35-36 — "Vision breaks: … anything a human can't observe via the
simulator." VISION.md:3-4 — "An agent's whole world is its open tabs; every
turn the world is rebuilt from `generate_interface()`." agent.md:20 — "State
is tabs, not transcript … render live state in `generate_interface()`." When a
fresh tab silently computes from another tab's global state, tab state is not
authoritative and the simulator cannot faithfully reproduce the agent's world.

## Suggested fix

App-shaped, zero core edits — in both `execute()` methods change the fallback
guard to the already-established pattern:

```python
if not state and not tab_label:
    state = _POOLS.get(key, {})   # _DOCS.get(key, {}) in source_compare
```

Keep the module global only for tab-less/offline callers, keep echoing the
resolved dict into `_update_tabs`, and do not touch `core/`, `api_service/` or
`apps/_lib/`. Verify by observation, not assertions (agent.md rule 1): in
`python -m cli_service.server -s`, open two labeled tabs per app with different
state, confirm each `list` reads only its own tab and a fresh tab B reads
empty, then read the rebuilt context to confirm the rendered world matches.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

