# [P1] Diary system tab renders full today's entry every turn without truncation

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/diary/diary_handler.py:17-46` (`generate_interface` emits the entire `entry.content` into the persistent `[Diary]` tab each render)
  - `core/app/app_manager.py:545-618` (`get_agent_context` rebuilds full context from tab interfaces every turn)
  - `core/diary/diary_service.py` (diary is append-only; today's entry can grow throughout the day)

## Problem
`DiaryHandler.generate_interface` appends today's full diary body line-for-line into the system tab:

```python
# core/diary/diary_handler.py:36-39
if entry and entry.content:
    lines.append("  Entry:")
    for line in entry.content.split("\n"):
        lines.append(f"  {line}")
```

Diary entries are append-only (`write_diary` adds to today's entry), so the rendered content can grow unbounded over the course of a day. Because the `[Diary]` tab is persistent and context is rebuilt every turn, this entire entry is re-sent on every turn whenever `show_diary` is enabled, even when no diary changes occurred.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." A growing diary body in the always-on system tab consumes prompt budget repeatedly and competes with task-relevant app state, reducing effectiveness for small/local models. (Distinct from `issues/043-persistent-system-tab-help-bloat-p1.md`, which targets static help/command text rather than dynamic entry growth.)

## Suggested fix
Keep diary fully stored and accessible, but make the tab rendering lean (one session, app-shaped/core-diary-handler change):
1. In `core/diary/diary_handler.py`, cap the rendered today-entry preview in `generate_interface` (e.g. last N lines or last N chars, using a clear marker like `... (earlier entry truncated, X chars total)` and/or showing total size/line count). Prefer showing the most recent tail since diary is append-only.
2. Preserve `write_diary` append behavior and `list_diary`/storage returning full content so nothing is lost; ensure command hints remain usable.
3. Optionally reuse `apps._lib.output.truncate_text` or a small local cap to stay consistent with other bounded renderings.
4. Observe via `python main.py -s`: after multiple `write_diary` appends, the `[Diary]` tab stays compact each turn while `list_diary` still reveals full history.

## Builder notes
Fixed by build/fix. Core change was unavoidable: the unbounded rendering lives
in the persistent `[Diary]` system tab produced by `core/diary/diary_handler.py`
(no dept-owned app dir involved). `DiaryHandler.generate_interface` now renders
only a bounded tail of today's append-only entry (last 12 lines / 1200 chars)
plus a marker `... (earlier entry truncated: N lines, N chars total; full
content via list_diary)`. Storage, `append_diary`, and `list_diary` are untouched
so full content is never lost; command hint retained. Constants
`_DIARY_TAB_MAX_LINES` / `_DIARY_TAB_MAX_CHARS` added at module level.

Added an #048 observation block to `tests/sim_observe.py` (no assertions) that
appends a 69-line/~4.9k-char diary body and reads the tab back. Verified via
`python3 tests/sim_observe.py` (exit 0): the `[Diary]` tab stayed compact
(last 12 lines + truncation marker: "70 lines, 4926 chars total") while
`list_diary` returned the full 4926-char entry (`has_first_line=True`,
`has_last_line=True`). Full session completed cleanly (no regressions).

Commit: `fix: #048 cap [Diary] system tab rendering to a bounded tail`
