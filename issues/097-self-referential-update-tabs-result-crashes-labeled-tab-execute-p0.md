# [P0] Self-referential `_update_tabs` result crashes execute on labeled tabs (4 FS apps)

- Status: open
- Area: vision
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/list_directory/handler.py:176-182`
  - `apps/file_watch/handler.py:216-222`
  - `apps/write_to_file/handler.py:85-91`
  - `apps/edit_file/handler.py:136-142`
  - `core/app/app_manager.py:428-444` (`process_tab_operations`), `core/app/app_manager.py:620-635` (`update_tab_params` → `json.dumps`)
  - `core/agent/runner.py:749-750` (`_do_execute`), `sim_agent_service/simulator.py` (execute branch)

## Problem
Four FS app handlers persist the **entire result object into its own `_update_tabs` payload**, creating a Python reference cycle. They pass `{"result": result}` where `result` is the same dict being mutated:

```python
# apps/list_directory/handler.py:176-182 (identical pattern in file_watch/write_to_file/edit_file)
if tab_label:
    result["_update_tabs"] = [
        {
            "app_id": "list_directory",
            "tab_label": tab_label,
            "params": {"result": result},   # <-- result["_update_tabs"][0]["params"]["result"] is result
        }
    ]
```

Other apps (`read_from_file`, `file_search`, `fetch_url`, `web_search`, `sqlite_query`, `http_api`, `feed_reader`) avoid this by copying first: `stored = {k: v for k, v in result.items() if not k.startswith("_")}` and storing `{"result": stored}`.

Both harnesses funnel the full in-memory result straight into `process_tab_operations` (`runner.py:750`; simulator execute branch), which calls `update_tab_params(existing.id, {"result": result})`. `update_tab_params` does `json.dumps(merged)` (`app_manager.py:634`). With the cycle present this raises:

```
ValueError: Circular reference detected
```

Because `runner._do_execute` has no exception guard around `process_tab_operations` (see also open issue 047), this aborts the turn; in the simulator it aborts `_dispatch`/the interactive step. The crash needs an existing labeled tab, so the standard `sim_observe.py` smokes (which execute without `tab_label`) miss it. Observed end-to-end against the real simulator stack (`make_services` → `install_app` → `dispatch`): open with `tab_label:"mytab"` then execute with the same `tab_label` crashes for **all four apps** with `ValueError: Circular reference detected`.

## Why it matters (vision link)
- VISION.md: "Every app human-drivable through the simulator (`python main.py -s`): a human must always be able to step into the agent's shoes." Execute into a labeled tab is a core flow (tab labels are central to `_open_tabs`/`_update_tabs` and tab affordances); a crash instead of observable output breaks that loop.
- VISION.md area 5 (vision breaks): "anything a human can't observe via the simulator." `agent.md` Testing rule 3 makes the simulator the contract; a hard crash is unobservable and unfollowable.
- It also produces drift in outcome vs. the unlabeled path (same handler works without a label, crashes with one), making observations dependent on tab-label details.

## Suggested fix
One-session, app-shaped fix (no core change needed): in all four handlers, build the persisted copy **before** assigning `_update_tabs`, matching the pattern already used by the other apps:

```python
stored = {k: v for k, v in result.items() if not k.startswith("_")}
result["_update_tabs"] = [
    {"app_id": "<id>", "tab_label": tab_label, "params": {"result": stored}}
]
```

Keep the full `result` as the execute return value (for past-action compaction) but never embed the live dict (or any ancestor of it) in the tab-update params. All four dirs are fs-dept-owned, so a single fs builder run can cover them.

Observe via the simulator with a labeled tab: `open` an app with `tab_label`, then `execute` with the same `tab_label`, and read the full context — it must show the updated tab and a normal success result, with no exception. Optionally add the labeled-tab open→execute→read case to `tests/sim_observe.py` so this regression is caught by the standard smoke.

## Builder notes
(leave empty; builder fills in what it did + commit)
