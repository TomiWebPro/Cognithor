# [P1] Extract shared app param coercion and tab snapshot/update helpers in `apps/_lib/`

- Status: open
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - Existing shared helpers: `apps/_lib/fs.py`, `apps/_lib/path_guard.py`, `apps/_lib/output.py`, `apps/_lib/interface.py`
  - Duplicated coercion/clamping patterns (examples): `apps/fetch_url/handler.py:20-29` (`_clamp_int`), `apps/file_search/handler.py:37-48` (`_coerce_int`), `apps/read_from_file/handler.py:15-20` (`_coerce_non_negative_int`), `apps/list_directory/handler.py:28-36`, `apps/web_search/handler.py:17-22`, `apps/sqlite_query/handler.py:24-32`
  - Duplicated tab snapshot/update plumbing (examples): `apps/read_from_file/handler.py:171-180`, `apps/write_to_file/handler.py:83-91`, `apps/list_directory/handler.py:174-182`, `apps/edit_file/handler.py:134-142`, `apps/file_search/handler.py:206-215`, `apps/file_watch/handler.py:263-274`, `apps/web_search/handler.py:249-259`, `apps/fetch_url/handler.py:331-340`, `apps/sqlite_query/handler.py:179-188`, `apps/terminal/handler.py:205-216` (variant shape)

## Problem
App handlers repeatedly reimplement two cross-cutting concerns: (1) safe coercion/clamping of numeric/string params (offsets, limits, max bytes/chars, timeouts, row caps) with slightly different defaults and bounds, and (2) constructing `_update_tabs` payloads that persist a sanitized result snapshot into the open tab. The logic is app-shaped but spread across many handlers:

```python
# coercion examples
def _clamp_int(value, default, lo, hi): ...
def _coerce_int(value, default, min_value=None, max_value=None): ...
# tab snapshot examples
tab_label = params.get("_tab_label") or params.get("tab_label")
if tab_label:
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [{"app_id": "<app>", "tab_label": tab_label, "params": {"result": stored}}]
```

Each handler chooses its own helper name, fallback behavior, and snapshot fields (e.g. some persist only on `success`, some always persist, terminal stores a custom subset). There is no shared helper in `apps/_lib/` for these concerns, unlike path/output/interface handling.

## Why it matters (vision link)
`VISION.md` emphasizes "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement" and "Lean and fast... bloat is the enemy" because context/state is rebuilt and persisted on every turn. Duplicated coercion/snapshot code increases maintenance cost and makes consistent bounding/lean persistence harder to enforce across apps, raising the chance that future handlers forget a cap or persist bulky result fields into tab state.

## Suggested fix
Extension-only, one-session refactor (inventive optimization; no core changes):
1. Add a small shared helper module in `apps/_lib/` (e.g. `apps/_lib/exec_utils.py` or `apps/_lib/tab_state.py`) providing generic primitives such as `coerce_int(value, default, min_value=None, max_value=None)`, optional string/bool coercers as needed, and a helper to attach a sanitized tab-state update (e.g. `attach_tab_update(result, params, app_id, state=..., condition=...)`) that strips internal `_` keys and centralizes label resolution.
2. Refactor at least 3 representative handlers to use the shared helper without changing external command/result semantics (good candidates: `list_directory`, `file_search`, `web_search`, and/or `fetch_url`), keeping per-app bounds/defaults explicit at call sites.
3. Ensure persisted tab `params` remain bounded/observable in the simulator (`python main.py -s` / execute path) and that existing open-tab rendering still shows essential state (success/error/results) with no behavioral regressions.
4. Document the helper briefly (docstring) so new apps adopt it instead of reimplementing coercion/snapshot boilerplate.

## Builder notes
(leave empty; builder fills in what it did + commit)
