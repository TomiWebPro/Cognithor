# [P1] ctx.list_open_tabs() reports zero-length interfaces for every ephemeral tab — audit apps see a false world

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:240-267` — `AppHandlerContext.list_open_tabs()`; offending field at `:261` (`"interface_text": rec.interface_text or ""`)
  - `core/app/app_manager.py:679-683` — `stored_interface = interface if is_persistent else None` (issue #075: ephemeral tabs durably store NULL)
  - `core/app/app_manager.py:978-985` — ephemeral render is kept only in `_interface_cache`, never written back to `interface_text`
  - `core/app/app_manager.py:772-777` — `list_open_apps()` is a fresh `SELECT *`, so it returns those NULLs
  - `core/app/app_manager.py:1125-1126, 1144-1157` — `get_agent_context` renders the *refreshed in-memory* records the agent actually sees
  - Consumers misled: `apps/context_audit/handler.py:94-116` (`itext = ... or ""` at `:108`, `"chars": len(itext)` at `:114`), `apps/stage_digest/handler.py:80-104` (`interface_text` preview)
  - Contrast: open #291/#293 are *waste* findings about this same accessor/field; neither notices the field is empty for ephemeral tabs

## Problem

Issue #075 made ephemeral tabs store `interface_text = NULL` and render on demand only during context assembly. The sanctioned app read path was never updated:

```python
# core/app/app_manager.py:251,261
records = self._app_tab_mgr.list_open_apps(agent_id)   # fresh SELECT -> interface_text is NULL
...
"interface_text": rec.interface_text or "",            # -> "" for EVERY ephemeral tab
```

The agent's real context is assembled from the refreshed in-memory records (`:1125-1126`), where ephemeral tabs have full text from `_interface_cache` (`:984`). So `ctx.list_open_tabs()` — the only legal way an app can read the tab world — reports a **false world**: every ephemeral app tab appears to have zero content.

Observable consequence: drive `context_audit` in `python -m cli_service.server -s` after opening app tabs whose interfaces are thousands of characters; its descriptors report `"chars": 0` for each (`context_audit/handler.py:108-114`), and `stage_digest` gets no interface preview. A human using the audit app to find context bloat sees an empty world where the agent sees a full one.

Cross-issue correction: the currently proposed fixes for open #291 and #293 would cement this bug — #291 asserts "no behavior depends on the extra field" and would return `len(rec.interface_text or "")` (= 0 for ephemeral tabs), and #293 requires audit `chars` values to remain unchanged. Both should adopt the render-on-read value instead.

## Why it matters (vision link)

VISION.md:3-4 / agent.md:20: "An agent's whole world is its open tabs; every turn the world is rebuilt from `generate_interface()`." VISION.md:22-23 and :35-36 require a human to step into the agent's shoes and flag "anything a human can't observe via the simulator" as a vision break. VISION.md:24-25 makes bloat accounting critical, so an audit app reporting `chars=0` is actively misleading. The fix is core-unavoidable but small and shared (one accessor); no app-to-app imports or `_lib/` edits are needed.

## Suggested fix

1. In `AppHandlerContext.list_open_tabs()` (`app_manager.py:240-267`), for records where `is_persistent` is false and `interface_text` is `None`, call a new `AppTabManager.read_render(record)` that reuses the existing `_generate_interface()` / `_interface_cache` path (`app_manager.py:547-583`, `:953-985`). Render-only — **no DB write** — so #075's invariant is preserved.
2. Expose a bounded `interface_chars` (and optionally a capped `interface_preview`) from that render; switch `context_audit:108-114` and `stage_digest:88` to the bounded fields.
3. Amend the proposed fixes for #291/#293 as described above.
4. Verify by observation (not assertion): in the simulator open several ephemeral tabs with large interfaces, run `context_audit`, and read the rebuilt context — `chars` must match the text actually rendered in the tab; re-running three turns must add no `interface_text` UPDATEs (per #075).

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

