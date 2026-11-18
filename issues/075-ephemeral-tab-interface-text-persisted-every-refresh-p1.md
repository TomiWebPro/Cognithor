# [P1] Ephemeral tab `interface_text` is persisted and rewritten on every refresh (avoidable per-turn DB churn)

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #manual)
- App/core paths:
  - `core/app/app_manager.py:224-256` (`open_app`: generates and stores `interface_text` for every new tab, persistent or ephemeral)
  - `core/app/app_manager.py:428-445` (`process_tab_operations`: on `_update_tabs` calls `update_tab_params`/`refresh_interface`, driving rewrites)
  - `core/app/app_manager.py:446-463` (`refresh_interface`: regenerates interface and always `UPDATE agent_open_apps SET interface_text = ?, updated_at = ?` for any tab)
  - `core/app/app_manager.py:465-467` (`refresh_interfaces`: refreshes all open tabs)
  - `core/app/app_manager.py:511-556` (`get_agent_context`: refreshes interfaces then reads `rec.interface_text` from loaded records to assemble context)
  - `core/app/app_manager.py:153,254,462,545,555,644` (schema/insert/update/read of `interface_text`)

## Problem
`interface_text` is treated as stored state for all tabs, including non-persistent (ephemeral) app tabs whose UI is fully derivable from `(app_id, tab_label, params, is_persistent)` via registered handlers/registry:

```python
# open_app (core/app/app_manager.py:243-256)
interface = self._generate_interface(...)
self._svc.execute(
    """INSERT INTO agent_open_apps (..., params, interface_text, is_persistent, ...)
       VALUES (..., ?, ?, ?, ...)""",
    (..., params_json, interface, int(is_persistent), ...),
)

# refresh_interface (core/app/app_manager.py:446-463)
new_interface = self._generate_interface(...)
self._svc.execute(
    "UPDATE agent_open_apps SET interface_text = ?, updated_at = ? WHERE id = ?",
    (new_interface, now, tab_id),
)
return new_interface
```

Context is rebuilt every turn (`get_agent_context` refreshes interfaces and assembles from tab interfaces), and app executions frequently update tab params. For ephemeral tabs this means repeated render+serialize+DB-write work to persist text that does not need durability beyond the current computed view.

## Why it matters (vision link)
`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Persisting and rewriting ephemeral interface snapshots adds avoidable SQLite churn and overhead on the hot path (open/execute/update/context build), competing with responsiveness and amplifying cost as tab count/results grow.

## Suggested fix
Make ephemeral tab interfaces derived instead of durably persisted, while preserving observable behavior (one session):
1. **Inventive optimization:** for `is_persistent == 0` tabs, stop storing rendered `interface_text` in DB on insert/update/refresh (e.g. write `NULL`/empty) and render on demand when assembling context or when an explicit interface is needed. Keep persistent/system tabs behavior unchanged unless clearly safe to optimize similarly.
2. Update `get_agent_context` (and any readers) to use a rendered-on-read path for ephemeral tabs: if `interface_text` is missing/NULL (or tab is ephemeral), call `refresh_interface` in-memory/render helper to produce the current interface from params without requiring a DB write; for persistent tabs continue using stored/cached text as today if needed.
3. Ensure `refresh_interface`/`update_tab_params`/`process_tab_operations` semantics remain correct (tab params still persisted; `_update_tabs` still updates visible state next render) and avoid redundant writes (`updated_at` churn) for ephemeral tabs when only derived interface would change.
4. Verify by observing in `python main.py -s`: open/update/execute ephemeral app tabs behave identically in rendered context, while DB updates for those tabs no longer rewrite large `interface_text` blobs on every refresh.

## Builder notes

Done (build/fix). Followed the Suggested fix: ephemeral (`is_persistent == 0`)
tab interfaces are now derived on demand instead of durably stored/rewritten.

Changes:
- `core/app/app_manager.py`
  - `open_app`: persists `NULL` as `interface_text` for ephemeral tabs (still
    returns the freshly rendered interface to callers); seeds the per-turn
    render cache with `(render_key, rendered_text)` for those tabs.
  - `refresh_interface`: for ephemeral tabs, renders from params via the
    registered handler and keeps the text only in the per-turn cache — never
    issues `UPDATE agent_open_apps SET interface_text/updated_at`. Persistent
    and system tabs keep their exact prior storage/no-op-skip behavior (cache
    text slot stays `None`, so the authoritative DB text is still read fresh).
  - `_interface_cache` value widened to `(render_key, Optional[str])`; all
    existing pop/clear sites are key-based and unchanged.
- `tests/sim_observe.py`: added a `#075` observation block (no assertions) that
  opens an ephemeral tab, prints the stored column and its in-context render,
  and spies on `interface_text` UPDATEs across three context rebuilds.

Core change reason (unavoidable): the entire issue lives in the frozen storage
layer (`core/app/app_manager.py` — insert/refresh/context assembly). No
app-owned code path controls whether `interface_text` is written to the DB, so
an app-shaped fix cannot address it. No dept-owned app dirs were touched.

Verification (observation, not assertion) — `python3 tests/sim_observe.py`
(exit 0), read output:
- `### #075 ephemeral interface: stored_interface_text=None is_persistent=0 rendered_in_context=True tab_id_in_context=True`
- `### #075 own interface_text UPDATEs over 3 context rebuilds: [] (ephemeral tab should contribute none)`
- Existing `#064` no-op-write observation unchanged: `params_updates=0 interface_updates=0 ... real_param_change_updates=1`.
- Additional execute-path check: after a labeled `text_diff` execute, params
  persisted the result, the stored `interface_text` stayed `NULL`, and the diff
  rendered in the context — open→execute→read loop still observable.

Commit: `fix: #075 derive ephemeral tab interfaces instead of persisting them`
