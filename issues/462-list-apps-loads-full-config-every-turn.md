# [P2] `__list_apps__` loads every enabled app's full `config` blob on every context build but reads only `app_id`

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps_service/database.py:435-440` — `list_enabled_agent_apps()` issues `SELECT * FROM agent_apps …`
  - `apps_service/database.py:463-472` — `_row_to_record()` materializes `config=row["config"]` (the full JSON string) into every record
  - `core/app/list_apps.py:31, 42-48, 67-76` — both `generate_interface()` and `execute()` call it; the only field ever read is `ia.app_id`
  - `core/app/app_manager.py:818` — `__list_apps__` is an always-open persistent system tab, so it renders on every rebuild
  - `core/agent/runner.py:139, 224` — two context builds per turn, each re-reading the full table

## Problem

The `[Available Apps]` system tab is rebuilt into context on every turn, and both of its handlers read the **entire** `agent_apps` row set including every app's stored `config` JSON:

```python
# apps_service/database.py:435-440
def list_enabled_agent_apps(self, agent_id):
    rows = self._svc.query(
        "SELECT * FROM agent_apps WHERE agent_id = ? AND is_enabled = 1 ORDER BY app_id",
        (agent_id,),
    )
    return [self._row_to_record(r) for r in rows]   # config=row["config"] at :469
```

```python
# core/app/list_apps.py:31, 42-58
installed = self._agent_app_mgr.list_enabled_agent_apps(agent_id)
for ia in installed:
    app = self._app_registry.get_app(ia.app_id)      # registry lookup for ALL installed apps
    ...
    lines.append(f'  {{open_app:"{app.app_id}"}}{detail}')   # ONLY app_id is ever used
```

`generate_interface()` uses only `ia.app_id`; `execute()` uses only `ia.app_id` and `len(installed)` (`list_apps.py:67-76`). The `config` string, `installed_at`, `updated_at`, `id`, `is_enabled` and the other fields are all loaded and discarded. Note also that `get_app()` is called for every installed app *before* the `_CATALOG_MAX_APPS = 24` display cap is checked (`list_apps.py:42-48`), so with 74–129 installs, ~100 registry lookups per render are also pure waste.

`core/agent/runner.py:139` and `:224` build the context twice per successful turn, so the cost is `2 × N` full-row reads plus `2 × (N − 24)` wasted registry lookups per turn for the life of the agent. Unlike note/diary bodies, this data never reaches `generate_interface()` at all, so the #041 context budget cannot bound it. This is the same waste class as the already-filed #292 (full note bodies), #453 (full past-action content), #326 (full diary body) and #296 (full `AppRecordStore` re-parse), but a different table/column/call site that none of them covers. It is also distinct from #045/#200 (which limit the catalog *display*) and #252/#255 (config *leakage via API routes*): those bound or expose the output; this one pays for discarded input on every turn.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33 names untruncated listings and duplicate context as first-class audit lenses. `__list_apps__` is a persistent system tab (`app_manager.py:818`), so its full-table read is paid on every rebuild even though only 24 lines are rendered. The fix needs one new narrow query method in `apps_service/` (not a frozen package) plus a two-line call-site swap in the frozen `core/app/list_apps.py`; the core edit is unavoidable because that handler *is* the system tab, but it is behavior-preserving and follows the sanctioned system-tab change path used by #045/#200 (see #353 for the frozen-core policy).

## Suggested fix

1. Add `AgentAppManager.list_enabled_agent_app_ids(agent_id)` in `apps_service/database.py` issuing `SELECT app_id FROM agent_apps WHERE agent_id = ? AND is_enabled = 1 ORDER BY app_id`, with no `_row_to_record()` call and no `config` column.
2. Switch `core/app/list_apps.py:31` and `:69` to the new id-list method; because only `app_id` was ever read, both `generate_interface()` and `execute()` output stay byte-identical.
3. Move the `get_app()` lookup inside the `shown < _CATALOG_MAX_APPS` guard (`list_apps.py:47`) so only displayed apps are resolved from the registry.
4. Observe per agent.md rule #1: drive `python -m cli_service.server -s`, read the `[Available Apps]` panel before and after — identical text, no visible change to the human-simulation loop, with the discarded `SELECT *` gone.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
