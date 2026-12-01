# [P2] source_dedup tab `Next:` handoff is truncated into invalid JSON and replayed every turn

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/source_dedup/handler.py:691-693` — `lines.append("  Next: " + _cap(focus, 360))` caps the full handoff JSON into the tab
  - `apps/source_dedup/handler.py:365-396` — builds `focus` with full per-source metadata (url/title/snippet/date/type) and an `alt` app
  - `apps/source_dedup/handler.py:506-508`, `:520-521` — `focus_hint` is serialized with `_HANDOFF_CHARS = 900` (`:46`) and stored in state
  - `apps/_lib/output.py:7-16` — `truncate_text` appends ` (N more chars)` even when called with `marker=""`, so `_cap()` output is not valid JSON
  - `core/app/app_manager.py:412-417` — `generate_interface()` re-runs on every context rebuild, so the line is paid on EVERY turn
  - Contrast: `issues/261-dangling-app-ids-in-handoffs.md:15` tracks this app's dead `query_planner` target, not the truncation; `issues/377` and `issues/375` are the same replay pattern on other apps

## Problem

After a successful analyze/record, the tab renders the ready-to-paste handoff as
one line, but caps it at 360 chars:

```python
# apps/source_dedup/handler.py:691-693
focus = state.get("focus_hint") or state.get("search_hint") or ""
if focus:
    lines.append("  Next: " + _cap(focus, 360))
```

`focus_hint` itself is typically 391+ chars because it carries full source
metadata. A fresh render with two near-duplicate sources produced:

```
  Next: {"app": "source_rank", "params": {"sources": [{"id": "s1", "url": "https://example.com/1",
  "title": "Report 1", "snippet": "The national weather service reported record rainfall across
  the region. Officia", "date": "2026-11-20", "type": "article"}]}, "alt": {"app":
  "provenance_check", "params": {"sources_json": "[{\"id\": \"s1\"}, {\"id\": \"s2\", \"origin\" (14 more chars)
```

`json.loads()` on the payload fails with `Invalid \escape` / `Unterminated string`
in every measured scenario (2 sources: 14 chars dropped; 30 sources / 15
clusters: 22 chars dropped). The agent cannot copy this `Next:` line into an
`open_app` call, and the same broken line is re-sent on every turn.

Measured on this checkout with `cl100k_base` and real handler renders:

| Scenario | Post-execute tab | `Next:` line | Compact pointer | Delta/turn |
|---|---:|---:|---:|---:|
| 2 duplicate sources | 185 tok | 122 tok | 84 tok | **-101** |
| 12 mixed sources | 254 tok | 122 tok | 153 tok | **-101** |
| 30 sources / 15 clusters | 502 tok | 125 tok | 398 tok | **-104** |

The full handoff is already available, valid, and paid once in the execute
result (`focus_hint`); only the tab copy is broken and recurring.

## Why it matters (vision link)

`VISION.md:24-25`: every wasted token in `generate_interface()` is paid on EVERY
turn. `VISION.md:22-23`: a human must be able to step into the agent's shoes — a
`Next:` cue that is unparseable JSON cannot be followed in the simulator at all,
even before considering the dead-app-id issue already tracked in #261. This is
an app-local rendering defect, no core or `_lib/` change needed.

## Suggested fix

One session, app-shaped:

1. In `apps/source_dedup/handler.py:691-693`, stop emitting `_cap(focus, 360)`.
   Render a short, **valid** handoff from the structured `state["focus"]`
   (`:370-385`) instead — e.g. a compact `{"app": "source_rank", "sources":
   ["<canonical>", "<mirror>"]}` that fits well under 360 chars, or a plain-text
   pointer `source_rank / provenance_check — full ready-to-paste params in
   execute result.focus_hint`. Keep the `No near-duplicates found (clean).`
   branch at `:694-695` unchanged.
2. Do **not** change `execute()`, the execute result, `focus_hint`, `_update_tabs`,
   caps, `config_schema`, error strings or `_EMPTY_HINT`; the full handoff stays
   exactly where it is already correct and one-shot.
3. Verify by observation in `python -m cli_service.server -s`: open the app,
   execute on two mirrors, confirm the rebuilt context tab is ~84 tok and the
   `Next:` line is either valid JSON (`json.loads` succeeds) or plain prose,
   while `execute_result.focus_hint` still pastes into a live `source_rank` tab.
   Run `python3 -m pytest tests/test_apps_source_dedup.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
