# [P2] Duplicate `(app_id, tab_label)` tabs route every `_update_tabs` to the first tab; the second tab never refreshes

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/app/app_manager.py:1310-1314` (`_find_tab_by_app_and_label()` returns the **first** match, ordered by `opened_at`)
  - `core/app/app_manager.py:947-955` (`process_tab_operations()` uses that single first match as the only `_update_tabs` target)
  - `core/app/app_manager.py:658-695` (`open_app()` caps label length at `:662` but never checks for an existing `(app_id, tab_label)` duplicate before INSERT)
  - `core/agent/runner.py:831-833` and `sim_agent_service/simulator.py:612-614` (both dispatch paths identify the target tab by `tab_label` alone; no `tab_id` reaches the lookup)

## Problem

Both execution paths stamp only `_tab_label` into the action, and the shared result handler resolves it with a first-match lookup:

```python
# core/app/app_manager.py:1310-1314
def _find_tab_by_app_and_label(self, agent_id, app_id, tab_label):
    for rec in self.list_open_apps(agent_id):
        if rec.app_id == app_id and rec.tab_label == tab_label:
            return rec        # first match (ORDER BY opened_at)
    return None

# :947-955 — the sole target of every _update_tabs entry
existing = self._find_tab_by_app_and_label(agent_id, tab_spec.get("app_id", ""), tab_spec.get("tab_label"))
if existing is not None:
    self.update_tab_params(existing.id, tab_spec.get("params", {}), agent_id=agent_id)
    self.refresh_interface(existing.id, agent_id=agent_id)
```

```python
# runner.py:831-833 and simulator.py:612-614 (identical)
tab_label = cmd.get("tab_label")
if tab_label:
    action["_tab_label"] = tab_label
```

`open_app()` has no uniqueness constraint on `(agent_id, app_id, tab_label)` — it only bounds label length. So a human or agent can open two tabs for the same app with the same label (e.g. two `web_search` tabs both labelled `Search`), then execute against the second one: `_update_tabs` carries only `{"_tab_label": "Search"}`, the lookup returns the **older** tab, and the second tab's params/text stay stale or empty forever. In the simulator the human sees two identically-labelled tabs of which one silently never changes — the world shown to the human and the tab the agent believes it updated diverge.

Non-duplication: #432 (`open`) is a *waste* issue about the same helper doing a full `list_open_apps()` scan, and at `:60` it explicitly declines to address duplicate labels ("otherwise keep the first-match behavior byte-identical") — it never files the correctness/observability consequence. #260 covers model-supplied reserved-key authority in this loop, #138 is first-match note-tab deletion in a different helper, #241 is first-match in `normalize_item`, #050 is a missing render helper. None reports that duplicate `(app_id, tab_label)` tabs cause updates to hit the wrong tab.

## Why it matters (vision link)

`VISION.md:3-4` — "An agent's whole world is its open tabs"; `VISION.md:22-23` — "a human must always be able to step into the agent's shoes"; `VISION.md:35-36` — "anything a human can't observe via the simulator" is a vision break. When two tabs share a label, the agent's update lands on a different tab than the human is watching, so the simulator can no longer faithfully show what the agent did. Core is unavoidable: the ambiguous lookup lives in the frozen `AppTabManager` (`VISION.md:12-15`), not in an app.

## Suggested fix

Core-local, one session (fix dept owns `core/`), behavior-preserving for the single-tab case:

1. Decide and enforce one contract for `(app_id, tab_label)` in `open_app()` (`app_manager.py:658-695`): either reject a duplicate with a clear `ValueError` at the single choke point shared by runner, simulator and `_open_tabs`, or return the existing tab id instead of inserting a second one. Prefer rejection — it makes the ambiguity observable.
2. Carry the unambiguous target through the result path: include `tab_id` in the `_update_tabs` spec where available and have `process_tab_operations()` (`:947-955`) prefer it, falling back to `_find_tab_by_app_and_label()` only when absent. Keep the shared lookup's `tab_label IS NULL` semantics unchanged.
3. Keep #432's projected-query optimization independent — do not couple this fix to that scan change.
4. Observe, don't assert: in `python -m cli_service.server -s`, open two same-labelled tabs of one app, execute against the second, and read the rebuilt context with `python3 tests/sim_observe.py`. Confirm the second tab now updates (or the duplicate open is cleanly rejected with a visible error) and no tab silently goes stale. Read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
