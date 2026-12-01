# [P1] `pdf_reader` and `handoff_card` re-render uncapped model request fields every turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/pdf_reader/handler.py:312-313` — `agent = params.get("agent_id") or ""`, `requested = params.get("filePath", "")`
  - `apps/pdf_reader/handler.py:314-324` — `f"  Requested file: {requested}"` appended to `request_lines` verbatim (`Agent:` likewise); `:347-357` — the only guard is `build_interface(...)` then `truncate_lines(..., max_lines=_INTERFACE_LINES, max_chars=10000)`
  - `apps/handoff_card/handler.py:287-294` — `agent` and `name` are capped with `_clean_str(..., 64)`, but `:291-292` appends `f"  Op: {params.get('op')}"` raw
  - `apps/handoff_card/handler.py:324-326` — same `truncate_lines(..., max_chars=10000)` guard
  - `apps/_lib/output.py:19-37` — `truncate_lines()` bounds total characters only; it slices whole lines and never bounds a single line's width, so one ~9,950-char line survives intact
  - `core/app/app_manager.py:957-1012, 1136-1144` — every open tab's interface is rebuilt on every context build

## Problem

Both renderers echo a model-controlled request value into the tab with no per-field cap, and the final 10,000-character guard does not help because it caps the *sum* of lines, not any single line:

```python
# apps/pdf_reader/handler.py:312-316
agent = params.get("agent_id") or ""
requested = params.get("filePath", "")
request_lines = []
if agent:
    request_lines.append(f"  Agent: {agent}")
if requested:
    request_lines.append(f"  Requested file: {requested}")
```

```python
# apps/handoff_card/handler.py:291-292
if params.get("op"):
    request_lines.append(f"  Op: {params.get('op')}")
```

Measured on this checkout by calling the real renderers with a 20,000-char English-prose value (cl100k_base):

| renderer | rendered chars | longest line | tokens/turn |
|---|---:|---:|---:|
| `pdf_reader` `filePath` | 10,070 | 9,951 | ~1,992 |
| `handoff_card` `op` | 10,070 | 9,949 | ~1,993 |

The "interface truncated" marker is appended, but the surviving line is itself unshortened and unmarked, so a human cannot tell which part was cut. The cost is paid on **every** tab rebuild for the lifetime of the tab, and scales with the number of such tabs the model opens. `handoff_card` is the lone gap in an otherwise capped request block (`Agent:`/`Name:` are `_clean_str(..., 64)`).

This is the next disjoint companion in the established request-echo series, not a duplicate: #274 names only `web_search`/`file_search`/`memory_search`/`list_directory`/`terminal`; #295 `call_site_audit`/`change_impact`; #390 `fetch_url`; #416 `feed_reader`/`html_to_text`/`http_api`; #470 `test_coverage_map`/`test_scaffold`/`test_selector`/`patch_sketch`; #473 names ten *other* apps plus `image_describe` (which shares this exact total-chars-vs-line-width mechanism). #375 (`pdf_reader`) is the post-execute text preview replay and #392 (`handoff_card`) is the full `cards_state` in the execute result — both are result-side, not request echoes. A repo-wide grep confirms no issue names `pdf_reader.filePath`, `pdf_reader.agent_id`, or `handoff_card.op` as an uncapped request echo.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33 names verbose interfaces and untruncated listings as a first-class waste, and VISION.md:22 requires a human to see exactly what the agent sees — a giant line silently kept by a total-char cap is not honestly observable. The fix stays inside each app renderer, so it fits VISION.md:12-15 extension-only growth with no core edit.

## Suggested fix

App-local only, one session; no core and no `apps/_lib/` edit (consistent with #470/#473):

1. In `generate_pdf_reader_interface()` and `generate_handoff_card_interface()`, run every echoed request value (`filePath`, `agent_id`, `op`, `name`) through `apps/_lib/output.py::truncate_text` — short bound such as 200 chars plus its marker — *before* appending to `request_lines`. Keys/counts that identify the field stay intact.
2. Keep the raw value in `params` for `execute`: cap the display, not the request. Keep the existing `truncate_lines` guard as the final backstop.
3. Observe, do not assert (agent.md rule 1): in `python -m cli_service.server -s` / `tests/sim_observe.py`, open each tab with a >200-char value, READ the rebuilt context — each request line must show a short preview plus a visible marker, and `execute` must still receive the original value. Run `tests/sim_observe.py` and read the full output. No wording snapshots.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

