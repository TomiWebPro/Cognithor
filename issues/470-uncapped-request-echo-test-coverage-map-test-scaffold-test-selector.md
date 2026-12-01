# [P1] `test_coverage_map`, `test_scaffold`, `test_selector` and `patch_sketch` re-render uncapped model request blobs every turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/test_coverage_map/handler.py:534-538` — `params["source_paths"]` / `params["test_paths"]` appended verbatim as `Sources:` / `Tests:` lines; `:582-583` — `build_interface(...)` returned with no final render cap (unlike siblings that wrap in `truncate_lines`)
  - `apps/test_scaffold/handler.py:333-338` — `params["symbol"]` / `params["framework"]` echoed raw; `:369-370` — `build_interface(...)` with no final cap
  - `apps/test_selector/handler.py:367-372` — `params["paths"]` / `params["working_dir"]` echoed raw; `:401-402` — `build_interface(...)` with no final cap
  - `apps/patch_sketch/handler.py:455-461` — `params["path"]` echoed raw; `:491-494` — `build_interface(...)` with no final cap
  - `apps/_lib/interface.py:44-53` — `build_interface()` does `lines.extend(request_lines)` with no truncation, then `join_lines`
  - `core/agent/runner.py:833-849`; `sim_agent_service/simulator.py:233-258` — model-supplied `open_app` params pass through (reserved-key stripping bounds keys, not values)
  - `core/app/app_manager.py:1136,1144` — cache cleared and `refresh_interfaces()` re-renders every open tab on each context build
  - Contrast: `apps/code_scan/handler.py:1007-1009` and `apps/code_gate/handler.py:791-793` wrap `build_interface` in `truncate_lines(rendered, max_lines=50)`

## Problem

These four interfaces echo model-supplied request values straight into the rendered tab, and none applies the final render cap their sibling scanners use:

```python
# apps/test_coverage_map/handler.py:534-538
request_lines: list[str] = []
if params.get("source_paths"):
    request_lines.append(f"  Sources: {params['source_paths']}")
if params.get("test_paths"):
    request_lines.append(f"  Tests: {params['test_paths']}")
...
return build_interface(_APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT)  # :582
```

`build_interface` (`apps/_lib/interface.py:44-53`) just joins the lines, so a tab opened with `{"source_paths": "<20 KB of text>"}` re-sends that exact line on *every* context rebuild. Measured on this checkout by calling each real renderer with no result:

```text
test_coverage_map {"source_paths":"A"*20000,"test_paths":"B"*10000}
  -> 30,154 render chars; longest line 20,011; ~7,538 tokens
test_scaffold    {"symbol":"S"*20000}
  -> 20,217 render chars; longest line 20,010; ~5,054 tokens
test_selector    {"working_dir":"W"*20000}
  -> 20,102 render chars; longest line 20,007; ~5,025 tokens
patch_sketch     {"path":"P"*20000}
  -> 6,070 render chars; longest line 5,953; ~1,517 tokens
```

The global char budget (#041) only engages above 32,000 chars and collapses a tab *whole* rather than trimming the line, so the cost is paid once and the oversized request becomes unobservable precisely when it is largest. #401 (`test_coverage_map`) and #384 (`test_scaffold`) cap declared *result* config keys; neither bounds these `request_lines` echoes, and `test_selector` / `patch_sketch` are not covered there at all.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33 names verbose interfaces and untruncated listings as first-class waste, and VISION.md:22 requires a human to see exactly what the agent sees — a line silently dropped by compaction is not observable. The fix is app-local, so it fits VISION.md:12-15 extension-only growth with no core edit.

## Suggested fix

App-local, one session; no core or `apps/_lib/` edit:

1. In each of the four `generate_*_interface()` functions, run the echoed request values through `apps/_lib/output.py::truncate_text` (about 200 chars plus its truncation marker) before embedding them in `request_lines` / `success_lines`. Keep the raw value in `params` for `execute` — only the rendered echo is bounded.
2. Add the same final `truncate_lines(rendered, max_lines=50)` guard used by `code_scan` (`:1008`) and `code_gate` (`:792`) to all four renderers, so no other field can bypass the cap.
3. Observe, don't assert (agent.md rule 1): open each app's tab in `python -m cli_service.server -s` / `tests/sim_observe.py` with a >200-char request value (`source_paths`, `symbol`, `working_dir`, `path`), READ the rebuilt context — each `request_lines` entry must show the cap marker, `execute` must still receive the original value, and a short request must render exactly as before. Run `tests/sim_observe.py` and read the full output.

Not a duplicate of open #274 (names only `web_search`, `file_search`, `memory_search`, `list_directory`, `terminal`) or #295 (names only `call_site_audit`, `change_impact` and explicitly establishes the disjoint-app companion pattern). Neither names any of these four apps; a repo-wide grep confirms no issue treats `source_paths` / `symbol` / `working_dir` / `path` as an uncapped request echo. #401 and #384 concern undeclared result-cap config, and #308 / #390 / #416 concern other apps' code/URL echoes. No open issue covers these four request echoes.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
