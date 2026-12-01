# [P1] file_watch ignores its stored baseline; every diff turn requires re-pasting the full snapshot

- Status: done
- Area: leverage
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths: `apps/file_watch/handler.py:297-314` (`execute`), `:307-313` (`_update_tabs`), `:189-195` (only explicit `previous_snapshot` is read), `:269` (tab hint); `core/app/app_manager.py:1316-1337` (params merge); `core/app/app_manager.py:244-271` (`ctx.list_open_tabs` accessor)

## Problem
`file_watch` persists the baseline into its own tab on every execute:

```python
# apps/file_watch/handler.py:305-313
tab_label = params.get("_tab_label") or params.get("tab_label")
if tab_label:
    result["_update_tabs"] = [{
        "app_id": "file_watch", "tab_label": tab_label,
        "params": {"result": result},
    }]
```

`AppTabManager.update_tab_params` merges those params into the tab (so
`result.snapshot` stays in the agent-scoped tab row). But the next execute
reads only the caller-supplied value:

```python
# apps/file_watch/handler.py:302
previous_snapshot=params.get("previous_snapshot"),
```

There is no fallback to the stored `result.snapshot`. The tab hint says
`baseline snapshot taken (pass previous_snapshot to compare)`
(`handler.py:269`) but never says where to obtain it, and the tab renders only
the first 20 entries in display form (`[f] name size=... mtime=...`,
`handler.py:271-278`), not the JSON the parameter requires. So every watch
turn the model must go back to the previous execute result in past actions and
copy its whole `snapshot` object into the next call. Measured on a 30-entry
directory: 2,530 chars / 632 tokens (len//4; 995 cl100k) per re-paste; at the
200-entry cap the snapshot JSON is 15,000 chars / 3,750 tokens. The state the
app already holds is ignored for the one job it exists to do.

## Why it matters (vision link)
`VISION.md:17` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy" — and the
tab-state principle at `VISION.md:3-5`: state should live in tabs so the agent
does not re-state it. `audits/README.md:13-14` names "holds state the agent
must re-paste every turn" as a core anti-pattern. Re-pasting a 3,750-token
JSON blob also invites malformed/partial snapshots in small models, which
silently produce wrong diffs. This is agent ergonomics, not a security defect;
the path guard and caps are already correct.

## Suggested fix
App-shaped, inside `apps/file_watch/handler.py` only:

1. In `FileWatchHandler.execute`, when `previous_snapshot` is absent (or not a
   dict) and `_tab_label`/`tab_label` is present, call the existing
   `self.ctx.list_open_tabs(params.get("agent_id"))` accessor
   (`core/app/app_manager.py:244-271`), find the row matching `app_id ==
   "file_watch"` and that label, `json.loads` its `params`, and pass
   `row["result"]["snapshot"]` as `previous_snapshot`. Scope by both
   `agent_id` and label; skip on any parse error. No core change, no SQL.
2. Keep an explicitly supplied `previous_snapshot` as an override so existing
   callers/tests (`tests/test_apps_file_watch.py:54-62`) keep working.
3. Add `used_stored_baseline: true` to the result for observability, and
   replace the existing line at `handler.py:269` with a one-line next step:
   `Next: execute {"path":"..."} to compare against the stored baseline.`
   (replace, do not append — every added tab line is paid every turn).
4. Verify: open a labeled tab, execute a baseline, add a file, execute again
   with only `{"path": ...}` and confirm `compared: True`, correct
   `changes.added`, and no `previous_snapshot` in the second call.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
