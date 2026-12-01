# [P1] `call_site_audit` and `change_impact` re-render uncapped model request blobs on every turn

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/call_site_audit/handler.py:408-411` — raw `func` / `paths` echoed into `request_lines`; `:436-438` — raw `focus_hint`; `:441-449` — `build_interface(...)` with no final cap
  - `apps/call_site_audit/handler.py:461-467` — `stored["paths"] = params.get("paths", "")` persists the full value into tab params via `_update_tabs`
  - `apps/change_impact/handler.py:618-623` — raw `target` / `paths` echoed; `:675-677` — `build_interface(...)` with no final cap
  - `apps/_lib/interface.py:35-53` — `build_interface` concatenates `request_lines` verbatim; it applies no truncation
  - Contrast the sibling scanners: `apps/code_scan/handler.py:1007-1009` and `apps/code_gate/handler.py:791-793` both wrap `build_interface` in `truncate_lines(rendered, max_lines=50)`
  - Open #274 covers this echo class only in `web_search`, `file_search`, `memory_search`, `list_directory`, `terminal` — neither app here is named there

## Problem

Both interfaces echo model-supplied request values straight into the rendered
tab, and neither applies the final render cap their sibling scanners use:

```python
# apps/call_site_audit/handler.py:408-411
fname = params.get("func") or (result or {}).get("func", "")
request_lines = [f"  Func: {fname}"] if fname else []
if params.get("paths") or (result or {}).get("paths"):
    request_lines.append(f"  Paths: {params.get('paths') or (result or {}).get('paths')}")
...
return build_interface(_APP_ID, tab_label, request_lines, result, success_lines, ...)  # :441-449

# apps/change_impact/handler.py:618-623
if target: request_lines.append(f"  Target: {target}")
if params.get("paths") or (result or {}).get("paths"):
    request_lines.append(f"  Paths: {params.get('paths') or (result or {}).get('paths')}")
```

`build_interface` (`apps/_lib/interface.py:44-53`) just joins the lines, so a
tab opened with `{"paths": "<50 KB of text>"}` re-sends that exact 50 KB line on
*every* context rebuild. `call_site_audit` additionally persists the full value
in tab params (`:463`). The global char budget (#041) only engages above 32,000
chars and collapses a tab *whole* rather than trimming the line, so the cost is
paid once and the oversized request becomes unobservable precisely when it is
largest. `code_scan` and `code_gate` already guard the whole render with
`truncate_lines(rendered, max_lines=50)`; these two are outliers.

## Why it matters (vision link)

`VISION.md:24-25`: "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." `VISION.md:33` names verbose interfaces and
untruncated listings as audit targets, and `VISION.md:22` requires a human to
see exactly what the agent sees — a line silently dropped by compaction is not
observable. The fix is app-local, so it fits `VISION.md:12-15` extension-only
growth with no core edit.

## Suggested fix

App-local, one session; no core or `_lib` edit required:

1. In both `generate_*_interface` functions, run `func`, `paths`, `target` and
   `focus_hint` through `apps/_lib/output.py::truncate_text` (about 200 chars
   plus its truncation marker) before embedding them in `request_lines` /
   `success_lines`. Keep the raw value in `params` for `execute` — only the
   rendered echo is capped.
2. Add the same final `truncate_lines(rendered, max_lines=50)` guard used by
   `code_scan` (`:1008`) and `code_gate` (`:792`) to both renderers, so no other
   field can bypass the cap.
3. Observe, don't assert: open `call_site_audit` and `change_impact` tabs in
   `python -m cli_service.server -s` with a >200-char `paths` value, then READ
   the rebuilt context. The `Paths:` line must show the cap marker, `execute`
   must still receive the original value, and the rest of the interface must be
   unchanged. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

