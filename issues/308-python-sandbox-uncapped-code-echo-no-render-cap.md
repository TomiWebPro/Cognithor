# [P1] `python_sandbox` re-renders uncapped model code on every turn and has no final render cap

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/python_sandbox/handler.py:370-378` — up to 8 model-supplied `code` lines are appended verbatim with no per-line char cap
  - `apps/python_sandbox/handler.py:408-415` — `build_interface(...)` is returned with no final `truncate_lines()` guard
  - `apps/python_sandbox/handler.py:433-443` — `stored["code"] = str(params.get("code", ""))` persists the full code inside `result` as well
  - `apps/_lib/interface.py:35-53` — `build_interface()` joins `request_lines` verbatim and applies no truncation
  - `core/app/app_manager.py:1311-1320` — `update_tab_params` merges, so the top-level `code` key survives alongside the new `result.code`, storing the blob twice
  - `core/app/app_manager.py:1059, 1014-1017, 1125-1126, 973-976, 562` — the per-turn cache is cleared and `generate_interface()` re-runs for every tab on every context rebuild
  - Contrast the capped output path at `apps/python_sandbox/handler.py:395-397` and the capped sibling scanners `apps/code_scan/handler.py:1007-1009`, `apps/code_gate/handler.py:791-792`, `apps/flaky_detector/handler.py:450-453`, `apps/commit_message/handler.py:397-400`

## Problem

The stdout side is strictly bounded, but the echoed request side is not:

```python
# apps/python_sandbox/handler.py:370-378
code = params.get("code") or (result or {}).get("code") or ""
request_lines: list[str] = []
if code:
    code_lines = str(code).splitlines()
    request_lines.append("  Code:")
    for line in code_lines[:8]:
        request_lines.append("    " + line)          # no truncate_text — arbitrary width
    if len(code_lines) > 8:
        request_lines.append(f"    ... ({len(code_lines) - 8} more code lines)")
```

```python
# :408-415 — no final cap, unlike the sibling scanners
return build_interface("python_sandbox", tab_label, request_lines, result,
                       success_lines, 'Not executed yet. ...')
```

A model can open `python_sandbox` with `{"code": "<8 lines × 12,000 chars>"}`; `build_interface` just joins those lines, so the tab renders ~96 KB of echoed code. Because state is tabs and not a transcript (agent.md rule 1), `generate_interface()` re-runs on this tab on **every** context rebuild, so that ~96 KB is re-sent to the model every turn indefinitely. `execute()` additionally copies the full code into `result.code` (`:436`), and `update_tab_params` merges rather than replaces (`app_manager.py:1311-1320`), so one tab's params JSON holds the blob **twice** — doubling both the persisted size and the per-turn `_interface_render_key` JSON-dump/SHA-256 work (`app_manager.py:585-616`). The global char budget (#041) only engages above 32,000 chars and then collapses the *whole tab*, so a human loses observability exactly when the echo is largest.

Open #274 names only `web_search`, `file_search`, `memory_search`, `list_directory`, `terminal`; #295 names only `call_site_audit` and `change_impact`. No waste issue names `python_sandbox` (its other issues, #099/#213, are security), and #302 covers persisted working datasets, not an uncapped request echo.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy" (primary lens). VISION.md:33 names verbose interfaces, untruncated listings and duplicate context as audit targets. VISION.md:22 requires that a human be able to step into the agent's shoes via the simulator; a tab wholly collapsed by compaction because of one oversized line is not observable. The fix is app-local, so it fits VISION.md:12-15 extension-only growth with no core edit.

## Suggested fix

App-local, one session; no core or `_lib` edit required:

1. Cap each echoed code line with `apps/_lib/output.py::truncate_text` (~200 chars plus its marker) before `request_lines.append` (`:376`), preserving the `... (N more code lines)` marker.
2. Wrap the `build_interface(...)` return at `:408` in `truncate_lines(rendered, max_lines=50, max_chars=10000)` like `code_scan` (`:1008`) and `code_gate` (`:792`), so no other field can bypass the cap.
3. In `execute()`, stop re-persisting `code` inside `result` (`:436`) — the top-level key already survives the `update_tab_params` merge — to remove the duplicate blob and the per-turn double hash. Keep the full code in `params` for `execute`; only bound what is rendered.

Observe, don't assert: open a `python_sandbox` tab in `python -m cli_service.server -s` with a >200-char code line, READ the rebuilt context before and after `execute` — the `Code:` line must show the cap marker, `execute` must still receive the original code, and a second turn must not grow the context. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

