# [P2] context_audit scans the whole tab store twice per execute and loads full interface_text only to measure its length

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/context_audit/handler.py:424-427` — first `_live_records(ctx, agent_id, max_tabs=<config>)` scan
  - `apps/context_audit/handler.py:429-435` — second, wider `_live_records(ctx, agent_id, _HARD_MAX_TABS)` scan (100 tabs) solely to find the app's own tab
  - `apps/context_audit/handler.py:100-116` — `_live_records()` — `itext = _field(rec, "interface_text")` at `:108`, used only as `"chars": len(itext)` at `:114`
  - `core/app/app_manager.py:772-777` — `list_open_apps()` is `SELECT * FROM agent_open_apps`, the fetch both scans trigger
  - Contrast: done #119 fixed this exact double-scan shape in `branch_gate`, `handoff_card` and `loop_control` only; `context_audit` is a later app with the same pattern. Open #270/#273 concern helper shape/fallback, not the duplicate scan. Issue #291 covers the shared accessor that supplies the oversized field.

## Problem

`context_audit.execute()` walks the entire open-tab store twice on every normal
(no `audit_state`) run:

```python
# apps/context_audit/handler.py:424-435
live = _live_records(ctx, agent_id, max_tabs=_clamp_int(
    params.get("max_tabs", config.get("max_tabs", _DEFAULT_MAX_TABS)),
    _DEFAULT_MAX_TABS, 1, _HARD_MAX_TABS,
)) if not audit_state else []
live_own = None
if not audit_state:
    for rec in _live_records(ctx, agent_id, _HARD_MAX_TABS):  # second full scan
        if rec.get("app_id") == "context_audit" and (
            not tab_label or rec.get("tab_label") == tab_label
        ):
            live_own = rec.get("params", {}).get("audit_state")
            break
```

Each `_live_records()` call goes through `ctx.list_open_tabs()` → `SELECT *`
and `json.loads()` on every tab's `params`. Worse, the descriptor builder
materializes each tab's full stored interface text only to discard the body:

```python
# apps/context_audit/handler.py:105-115
itext = _field(rec, "interface_text") or ""
out.append({
    ...
    "chars": len(itext) if isinstance(itext, str) else 0,
})
```

With 40 tabs × 10 KB of interface text, one `execute()` fetches/copies ~800 KB
(two scans) just to produce a count. The first scan's rows already contain
everything the second scan looks for; reusing them is behavior-neutral. Done
#119 established this class of redundancy as worth fixing — this app was
simply added later.

## Why it matters (vision link)

`VISION.md:24-25` makes per-turn waste a first-class cost, and `VISION.md:33`
names duplicate context/recomputation as an audit lens. `context_audit` is a
composition/diagnostic primitive run repeatedly in multi-step pipelines, so a
doubled full-store scan plus an oversized field copy is paid on every audit
step and scales with accumulated tab data.

## Suggested fix

App-local, one session, no core edit required:

1. Compute `live = _live_records(ctx, agent_id, _HARD_MAX_TABS)` once when
   `not audit_state`; derive the capped descriptor set from `live[:max_tabs]`
   and search that same `live` list for the own `context_audit` tab
   (`handler.py:424-435`). Keep the `audit_state`-provided path unchanged.
2. Replace the `len(itext)` computation with a bounded `interface_chars` field
   from the context accessor if #291 lands first; otherwise keep the local
   `len()` but avoid re-scanning the store.
3. Observe, don't assert: open several tabs (including a large interface), run
   `context_audit` with no `audit_state` through `python -m cli_service.server
   -s`, and READ the rebuilt context. `rows`, `chars`, `close_list` and own-tab
   state recovery must be byte-identical. Run `tests/sim_observe.py` and read
   the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
