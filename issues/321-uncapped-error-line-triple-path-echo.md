# [P2] Shared `error_line()` is uncapped; failed `edit_file` re-renders the same oversized path three times per turn

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/_lib/interface.py:24-28` — `error_line(result)` interpolates `result["error"]` verbatim; no `truncate_text` call. Every `build_interface()` caller (`:35-53`) inherits this.
  - `apps/edit_file/handler.py:85-90` — failed reads build `"File not found: {str(file_path)}"` / `"Is a directory: {str(file_path)}"` from the raw model-supplied `filePath`.
  - `apps/edit_file/handler.py:189-198` — the interface renders `Target file: {file_path}` (`:191`), then `error_line(result)` (`:197`), then `_error_detail_lines` → `File: {result['path']}` (`:156-157,198`) — the same string three times.
  - `apps/edit_file/handler.py:22-36` — `_tab_params_for_result` persists the raw `filePath` (`:33-35`) and the full `error` + `path` from `result` (`:31`), so the oversized value survives every rebuild.
  - `apps/_lib/output.py:7` — `truncate_text` already exists; it is simply not used on this path.
  - Contrast: #274 caps *request* echoes in `web_search`/`file_search`/`memory_search`/`list_directory`/`terminal` (not `edit_file`, not the error path); #071 added the extra detail lines but did not bound them.

## Problem

The shared error renderer has no width bound:

```python
# apps/_lib/interface.py:24-28
def error_line(result: Optional[dict]) -> str:
    err = "Unknown error"
    if isinstance(result, dict):
        err = result.get("error", err)
    return f"  Error: {err}"          # no cap
```

`filePath` is model-controlled and is never length-checked (`apps/edit_file/handler.py:46-67`, `apps/_lib/path_guard.py`). A model can open an `edit_file` tab with a multi-thousand-character `filePath` pointing at a nonexistent file. The failed execute then stores that string in `error` and `path` and persists both into tab params, and the rebuilt interface emits it **three times per turn**:

```text
  Target file: AAAA....(50 KB)
  Error: File not found: AAAA....(50 KB)
  File: AAAA....(50 KB)
```

Because state is tabs and never a transcript (agent.md rule 1), the one-time request becomes a permanent per-turn cost until the tab is closed; the global 32 KB budget (#041) only collapses the body after the cost is already paid, at which point the cause is no longer observable. The same uncapped `error_line()` is used by every app migrated under #050/#071, so one fix repairs the whole family, but the concrete tripled case is `edit_file`.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." `VISION.md:33` — "Waste: verbose interfaces, untruncated listings, duplicate context"; the duplicate path echo is literally duplicate context. `VISION.md:22` — a human stepping through the simulator should see a compact, honest error, not the same 50 KB string three times. The fix stays app-shaped: cap at the shared interface helper plus the one app's render sites, no core edit.

## Suggested fix

One session, no core edits (gate owns `apps/_lib/`, so land the helper change through a `proposals/_lib-requests.md` request if builders are not gate): cap `err` inside `apps/_lib/interface.py::error_line` with `truncate_text(str(err), max_chars=300)` (and coerce non-str errors to str). In `apps/edit_file/handler.py`, cap the `Target file:` line (`:191`) and the two `File:` echoes (`:157`, `:194`) with the same helper, keeping the uncapped value only in tab params if execute still needs it. Grep other `build_interface()` callers whose errors embed model input and cap those error strings too. Verify by observation in `python -m cli_service.server -s`: open `edit_file` with an oversized nonexistent `filePath`, execute, and read the rebuilt context — confirm a single bounded `... [truncated]` line per echo, both before and after execute. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
