# [P2] `api_diff` re-renders a model-supplied `op` with no render cap — ~4.1k tokens/turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/api_diff/handler.py:645-648` — `op = params.get("op") or ...` appended to `request_lines` verbatim
  - `apps/api_diff/handler.py:677-685` — `build_interface(...)` returned with **no** terminating `truncate_lines()` guard
  - `apps/_lib/interface.py:35-53` — `build_interface()` does `lines.extend(request_lines)` and joins; no cap of any kind
  - `apps/_lib/output.py:19-37` — `truncate_lines()` exists but is never called on this path (contrast `_INTERFACE_LINES`/`_INTERFACE_CHARS` at `handler.py:662-663`)
  - `core/app/app_manager.py:957-1012,1136,1144` — every open tab's interface is rebuilt on every context build

## Problem

`api_diff` is the only handler in the established request-echo series that renders a raw model-controlled field and then applies no final cap at all:

```python
# apps/api_diff/handler.py:645-648
op = params.get("op") or (result or {}).get("op", "")
request_lines: list[str] = []
if op:
    request_lines.append(f"  Op: {op}")     # verbatim
...
# :677 — no truncate_lines() backstop, unlike #295/#308/#470/#473 companions
return build_interface(_APP_ID, tab_label, request_lines, result, success_lines, EMPTY_HINT)
```

A tab opened with `{"op": "<long value>"}` persists that value in `agent_open_apps.params` and re-emits it on every rebuild until the tab is closed. `execute` rejects an unknown `op` but does not remove the tab, so the cost is paid for the tab's whole lifetime. Measured on this checkout by calling the real renderer with English-prose `op` values and `cl100k_base`:

| `op` chars | rendered chars | longest line | tokens/turn |
|---:|---:|---:|---:|
| 20,000 | 20,161 | 20,006 | ~4,137 |
| 50,000 | 50,161 | 50,006 | ~10,274 |

There is no 8k/10k aggregate guard either — the value is genuinely unbounded until the #041 context budget engages, and 20k stays below that budget so the full ~4.1k is paid. Unlike the #494 mechanism, this is not a total-chars cap letting one long line through: there is no cap here at all.

Not a duplicate: #367 covers `api_diff`'s *execute-result* duplicate of `baseline_json`, not the interface. The request-echo series names other apps only — #274, #295, #308, #416, #470, #473, #494 — and none names `api_diff` or its `op` field.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33 lists verbose interfaces and untruncated listings as a first-class waste; VISION.md:22-23 requires a human to see exactly what the agent sees. The fix is app-local, so it fits VISION.md:12-15 extension-only growth with no core edit.

## Suggested fix

1. In `generate_api_diff_interface()`, cap `op` with `apps/_lib/output.py::truncate_text` (short bound such as 200 chars plus its marker) *before* appending to `request_lines`. Keep the raw value in `params` for `execute` — cap the display, not the request.
2. Add the standard final backstop `truncate_lines(rendered, max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS)` before returning, matching the pattern #295/#470/#473 prescribe for their apps.
3. Observe, don't assert (agent.md rule 1): in `python -m cli_service.server -s` / `tests/sim_observe.py`, open an `api_diff` tab with a >200-char `op`, READ the rebuilt context — the line must show a short preview plus a visible truncation marker, and `execute` must still receive the original value. Run `tests/sim_observe.py` and read the full output. No wording snapshots.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
