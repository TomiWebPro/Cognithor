# [P2] list_directory persists the full 200-entry slice in tab params while rendering only 50

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-b
- App/core paths:
  - `apps/list_directory/handler.py:14-26` — `_tab_params_for_result` stores every non-underscore result key, including the full `entries` list (up to `limit=200`).
  - `apps/list_directory/handler.py:157,170-171` — `generate_list_directory_interface` renders only `entries[:50]` and a `... and N more entries` line.
  - `apps/list_directory/handler.py:203-209` — `execute()` attaches `_update_tabs.params` built from that full stored result.
  - Contrast (same defect already fixed in siblings): `apps/file_search/handler.py:60-73` (`_PERSIST_MATCH_CAP = 20`), `apps/read_from_file/handler.py:261-267` (`_MAX_PERSISTED_PREVIEW_CHARS = 1000`).

## Problem
When a labeled `list_directory` tab is executed, the result's `entries` array is
persisted into `agent_open_apps.params` in full, but the tab interface only ever
renders the first 50 entries:

```python
# apps/list_directory/handler.py:21-25
stored = {k: v for k, v in result.items() if not k.startswith("_")}
tab_params = {"result": stored}   # "entries" holds up to 200 entries
...
# handler.py:157
for entry in entries[:50]:        # only 50 are rendered
```

Measured on a 200-file directory with `limit=200` (cl100k_base, same tokenizer as
`scripts/app_audit.py`):

- Persisted tab-params JSON: **4,925 tok / 14,413 chars**, 200 entries stored.
- Post-execute rebuilt interface: **630 tok / 2,623 chars**, 50 entry lines.
- If `entries` were capped to the 50 rendered: persisted params **1,127 tok**,
  i.e. **~3,798 tok per listing tab of stored state is never displayed** but is
  written to the DB and re-read/re-serialized on every context rebuild.

This is distinct from closed #011 (which bounded the execute result to a 200
slice): the result is bounded, but the *persisted tab copy* was never tightened
to the render budget, unlike `file_search` (#065) and `read_from_file` (#051).

## Why it matters (vision link)
`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy." Tab params are
re-serialized on each rebuild; storing 4× the rendered preview compounds DB,
allocation and memory cost across every turn the tab stays open, with zero
information gain for the human/agent view.

## Suggested fix
App-shaped, one session, in `apps/list_directory/handler.py` only:
1. In `_tab_params_for_result` (handler.py:14-26), cap `result["entries"]` to the
   50 the renderer shows and add an `entries_omitted` count (plus an optional
   `params_compacted` flag) so the true `entry_count` stays visible — mirror
   `_compact_result_for_tab_params` in `apps/file_search/handler.py:60-73`.
2. In `generate_list_directory_interface` (handler.py:156-171), add the omitted
   count to the existing `... and N more entries in this slice` line so the
   compact stored shape renders identically to the full one.
3. Leave the immediate `execute()` return value unchanged; only `_update_tabs`
   params should shrink. Add a short manifest version note if desired.
4. Verify by observation (`tests/sim_observe.py`): a 200-entry listing still
   shows "Showing: 1-200 of 200" and "+150 more entries", while persisted params
   hold 50 entries and `entries_omitted: 150`.

## Builder notes
tab params compacted: 5-row slice + entries_omitted. batch-e1 65668e6.
