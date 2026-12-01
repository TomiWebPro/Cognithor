# [P1] `code_outline` and `research_loop` re-render an uncapped `Mode:`/`Trend:` line on every context rebuild

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/code_outline/handler.py:421` — `mode = params.get("mode") or (result or {}).get("mode", "outline")` (no cap); `:424` — `request_lines = [f"  Mode: {mode}"]`; `:472-479` — returns `build_interface(...)` with **no terminating `truncate_lines` at all** (only the result rows are capped at `:462-466`).
  - `apps/code_outline/manifest.py:11` — `mode` is declared with an enum, but the renderer at `:421` neither validates nor bounds it.
  - `apps/research_loop/handler.py:803` — `mode = str(state.get("last_mode") or params.get("mode") or "intake")` (no cap); `:806` — `Mode:` line; `:810` — `Saturated: ... Trend: {state.get('trend', '')}` (no cap); `:834` — `truncate_lines(rendered, max_lines=_INTERFACE_LINES)[0]` passes no `max_chars`.
  - `apps/_lib/output.py:7,19-35` — `truncate_lines` defaults to `max_chars=8000` and caps *total* characters, never a single line's width; `truncate_text` is the per-value helper.
  - `core/app/app_manager.py:1136,1144` — interface cache is cleared and every open tab re-rendered on each context build (twice per production turn).
  - Nearest issues (all disjoint): `issues/473-...:10` caps only `code_outline`'s `Path:`/`Target:`; `issues/500-...:9,25` names `Mode:` for `code_scan`/`code_gate` only; `issues/533-...:7-12` names six other apps; `issues/398-...` is a `research_loop` param-declaration drift issue and never mentions the renderer.

## Problem

Both renderers append a model-seeded string to the request section verbatim and bound only the whole interface (or nothing at all), so one long line consumes the entire budget and evicts the counts/rows that make the tab useful. Measured with the real renderers on this checkout using a 20,000-char value:

| app.field | rendered chars | longest line |
|---|---:|---:|
| `code_outline.mode` (`Mode:`) | 20,124 | 20,008 |
| `research_loop.mode` (`Mode:`) | 8,070 | 7,952 |
| `research_loop.loop_state.trend` (`Trend:`) | 8,070 | 7,923 |

`code_outline` has no final cap, so the full ~20k chars (roughly 5k tokens with ordinary text) are emitted on **every** rebuild. `research_loop` calls `truncate_lines(max_lines=...)` only; a single-line value survives up to the 8,000-char total budget (~2k tokens/turn). Values persist in tab params and are never removed by `execute`, so the cost is paid for the life of the tab.

This is the next disjoint batch in the established request-echo family. #473 explicitly names only `Path:`/`Target:` for `code_outline` (a builder following it leaves `Mode:` untouched); #500 names `Mode:` for `code_scan` and `code_gate` and holds their `truncate_lines(max_lines=50)` up as the exemplar — which is exactly the ineffective pattern `research_loop` uses, while `code_outline` lacks even that. #533 names six *other* apps for the same single-line-eviction mechanism. Neither `code_outline.mode` nor `research_loop.mode`/`trend` is named by any open issue.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33 names "verbose interfaces, untruncated listings, duplicate context" as the waste lens; VISION.md:22-23 requires a human to observe the tab via the simulator, but a giant line evicts the identifying rows. Caps stay inside each app's renderer, honoring VISION.md:12-15 extension-only growth.

## Suggested fix

App-local only; no core and no `apps/_lib/` edits (`truncate_text` is already importable in both handlers):

1. In both renderers, cap `mode` (and `trend` in `research_loop`) with `truncate_text(value, max_chars=120-200, marker='...')` *before* appending the `Mode:` / `Trend:` lines, keeping the labels intact.
2. Give `code_outline`'s `build_interface()` result at `:472` a final `truncate_lines(..., max_lines=..., max_chars=...)` like its sibling scanners (`apps/code_scan/handler.py:1007-1009`); give `research_loop`'s call at `:834` an explicit `max_chars` instead of relying on the 8,000-char default.
3. Keep the full values in tab params for `execute` — bound only what is displayed (per #274/#473/#500). Do not change result-row caps, mode validation in `execute`, or any `config_schema`.
4. Verify by observation, not assertion (agent.md:27-42): in `python -m cli_service.server -s`, open each tab with a 20k-char `mode`/`trend` and READ the rebuilt context — confirm a short preview plus marker, that counts/rows are still visible, and that normal short values render exactly as before. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

