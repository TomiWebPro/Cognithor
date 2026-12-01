# [P1] `data_join` / `data_profile` persist multi-megabyte working datasets into tab params, re-loaded and hashed every turn for a 10 KB preview

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/data_join/handler.py:22-32` (caps), `:210-224` (clamps), `:233-252` (state build), `:258-281` (`done()` returns full `sets_state`), `:416-430` (10 KB interface), `:482-491` (persists `sets_state` into params)
  - `apps/data_profile/handler.py:23-31, 202-205, 236-247, 252-270, 540-553` — same pattern with `rows_state`
  - `core/app/app_manager.py:772-777` (`SELECT *` loads all params), `:585-616` (`_interface_render_key` json.dumps + sha256 of full params), `:972` (json.loads per rebuild)

## Problem

Both apps cap what the *model sees*, but persist the entire working dataset into the tab's `params`. In `data_join`:

```python
# apps/data_join/handler.py:258-281 (done())
return {
    ...
    "preview": preview,                       # capped by _render_preview(max_chars)
    "sets_state": state,                      # FULL dataset, no total-size cap
}

# apps/data_join/handler.py:482-491 (execute)
stored = {k: v for k, v in result.items()
          if not k.startswith("_") and k != "sets_state"}
result["_update_tabs"] = [{
    "app_id": _APP_ID, "tab_label": tab_label,
    "params": {"result": stored, "sets_state": sets_out},
}]
```

`_HARD_MAX_SETS = 20`, `_HARD_MAX_ROWS = 200`, `_MAX_COLS = 20` and `_CELL_CHARS = 120` (`handler.py:22-32`) bound individual dimensions, but `state` is built from every submitted set/row (`:233-252`) and returned uncapped — roughly 20 × 200 × 20 × 120 ≈ **9 MB of JSON** in one tab's params. `data_profile` does the same with `rows_state` (`:236-247`, `:270`, `:540-553`; up to 200 rows × 40 cols × 1000 chars per cell).

The rendered interface, by contrast, shows only `preview.splitlines()[:14]` and is truncated to 10 KB (`data_join/handler.py:416-430`). Every context rebuild then pays for data the model never receives:

```python
# core/app/app_manager.py:772-777
rows = self._svc.query("SELECT * FROM agent_open_apps WHERE agent_id = ? ...")
# core/app/app_manager.py:606-616
payload = {..., "params": self._get_params_dict(record.params), ...}
raw = json.dumps(payload, sort_keys=True, default=str)
return hashlib.sha256(raw.encode("utf-8")).hexdigest()
```

So each turn selects the multi-MB params blob, JSON-serializes and hashes it for the render key, then JSON-decodes it again — to reproduce a tab that is itself capped at 10 KB. This is the "untruncated results persisted into context" class (#004/#059) applied to two apps that were never touched, and it is distinct from #274/#295 (model-supplied *request* echoes), #291 (`list_open_tabs()` copying `interface_text`), #269 (per-tab `get_open_app`) and #115 (where canonical state lives).

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:32 — "Lean and fast" is an explicit audit lens. A human driving the simulator feels the latency, and VISION.md:36 requires everything to stay observable; a multi-MB hidden payload behind a 10 KB view breaks both. The fix is app-local, respecting VISION.md:12-15 (extension-only, core frozen).

## Suggested fix

App-local; no core edit needed.

1. In `data_join.execute` (`handler.py:482-491`) persist a bounded *render-relevant projection* in tab params: per set keep `name`, `row_count`, and at most the first ~20 already-capped rows, plus `total_chars` / `truncated` markers; cap the whole `sets_state` JSON at ~8-12 KB. Keep the full dataset in `ctx.app_store(agent_id, app_id)` (app-owned, bounded) and rehydrate on `execute` so `join`/`union`/`dedupe` still operate on all rows.
2. Apply the same projection to `apps/data_profile/handler.py:540-553` for `rows_state`, and check `csv_table` for the identical pattern.
3. Do not change the interface output or result shapes — only what is persisted into tab params.

Observe, don't assert: load 20 × 200 rows in the simulator, confirm the rebuilt tab stays ≤10 KB and shows the same preview, then run a follow-up `join` and confirm it still sees all rows; run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

