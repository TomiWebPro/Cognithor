# [P2] repo_map echoes the full capped state_json into every labeled execute result

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/repo_map/handler.py:787` — `result["state_json"] = _state_json(result)` on every result
  - `apps/repo_map/handler.py:789-800` — the same state is already written into the tab's `params.state_json` at `:797`, and `stored` at `:791` carries a third copy
  - `apps/repo_map/handler.py:598-602` — `_state_json` caps at 8,000 chars (~2,177 `cl100k_base` tokens)
  - `apps/repo_map/handler.py:562-595` — `_state_from` reads the authoritative copy back from `ctx.list_open_tabs`
  - `apps/repo_map/manifest.py:45` — `state_json` is documented only as the offline handoff field

## Problem
Every execute result carries the full capped `state_json`, even for a labeled
tab whose params already hold the identical string:

```python
# apps/repo_map/handler.py:786-800
result["agent_id"] = str(params.get("agent_id") or "")
result["state_json"] = _state_json(result)
tab_label = params.get("_tab_label") or params.get("tab_label")
if tab_label:
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [{
        "app_id": _APP_ID, "tab_label": tab_label,
        "params": {"result": stored, "state_json": _state_json(result), ...},
    }]
```

Measured with `cl100k_base` (the scanner's encoder,
`scripts/app_audit.py:80-85`) on real handler calls with synthetic modules
(docstring/imports/defs/class/`__main__` guard):

| Scenario | Labeled result | Top-level `state_json` inside it |
|---|---:|---:|
| 1 file | 2,981 tok | 367 tok (1,278 chars) |
| 8 files | 8,486 tok | 1,081 tok (3,903 chars) |
| 30 files (documented cap) | 14,740 tok | **2,177 tok (8,018 chars)** |

For a labeled tab the state is persisted into tab params at `:797` and read
back at `:562-595`, so the returned top-level copy is pure duplication on every
execute. A 5–10 step coding loop that maps a repo repeatedly pays it five to
ten times. A blanket removal would break the tab-less/offline handoff, which
does need the field, so the fix must be conditional.

## Why it matters (vision link)
`VISION.md:3-4` / `agent.md:21`: "State is tabs, not transcript … render live
state in `generate_interface()`." `audits/PLAN.md` Phase 1 #1 defines the rule:
`result.pop("state_json"/...)` when `tab_label` is set, keep it for tab-less /
offline calls. That pass fixed only `diagnose`, `research_loop` and
`change_brief`; open #367 (`api_diff`) and #376 (`recipe_book`) are the same
miss on other apps, and `repo_map` is another. This is measured per-execute
waste (up to ~2.2k tok), not a style nit.

## Suggested fix
In `RepoMapHandler.execute` (`apps/repo_map/handler.py:756-801`), after
`result["state_json"] = _state_json(result)` at `:787`, add:

```python
if tab_label:
    result.pop("state_json", None)
```

Read `tab_label` before that point (it is currently computed at `:789`) and
keep the `_update_tabs.params.state_json` assignment at `:797` unchanged, so the
tab stays authoritative and `_state_from` still transplants. Tab-less / offline
callers keep the field. Expected: -367 tok per execute typical, -2,177 at the
30-file cap; no interface, manifest or core change. Verify by executing `map`
on an open labeled tab (execute result has no `state_json`, tab params still do)
and by a tab-less execute (field still present). Run
`python3 -m pytest tests/test_apps_repo_map.py -q`.

## Builder notes
pop state_json from labeled-tab result; tab-less shape unchanged. batch-e1 65668e6.
