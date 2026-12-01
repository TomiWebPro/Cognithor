# [P2] `__diary__` tab re-reads the entire append-only day body every turn to render a 1.2 KB tail

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/diary/diary_handler.py:29-31` — `self._diary_svc.get_entry(agent_id, today)` on every `generate_interface()`
  - `core/diary/diary_handler.py:43-59` — keeps only the last 12 lines / 1,200 chars and discards the rest
  - `core/diary/diary_service.py:86-93` — `get_entry()` is `"SELECT * FROM agent_diary ..."` → returns the **full, unbounded `content` column**; its only caller is the handler above
  - `core/diary/diary_service.py:66-71` — `append_diary` makes `content` grow all day (append-only)
  - `api_service/main.py:94`, `sim_agent_service/simulator.py:153` — register the same `DiaryHandler` on both dispatch paths

## Problem

The renderer bounds *output* but not *input*. On every context rebuild the
whole growing diary body is fetched from SQLite, materialized as a Python
string and `split("\n")`'d, only for all but the last ~1.2 KB to be thrown away:

```python
# core/diary/diary_handler.py:29-31, 45-51
entry = self._diary_svc.get_entry(agent_id, today)   # SELECT * → full append-only body
...
all_lines = content.split("\n")
total_chars = len(content)
preview = "\n".join(all_lines[-_DIARY_TAB_MAX_LINES:])
if len(preview) > _DIARY_TAB_MAX_CHARS:
    preview = preview[-_DIARY_TAB_MAX_CHARS:]        # ~1.2 KB of a possibly megabyte body
```

```python
# core/diary/diary_service.py:86-90
row = self._svc.query_one(
    "SELECT * FROM agent_diary WHERE agent_id = ? AND date = ?", (agent_id, date))
```

Because the `__diary__` tab is a persistent system tab, its interface is rebuilt
every turn — twice in the runner (pre-LLM and post-command builds) — and the
cache is cleared at each turn boundary, so this full re-read is paid on every
rebuild on both the API and simulator paths. The fix in done #048 capped only
the rendered tail and explicitly left storage/read untouched. This call site is
distinct from open #315 (runtime-inspection API endpoints calling
`list_entries`/`batch_list_entries`) and open #203 (the `list_diary` command
result injected into `__past_actions__`) — both use different functions, so
fixing those leaves this per-turn tab read unbounded.

## Why it matters (vision link)

VISION.md:24-25 — context is rebuilt every turn, so work paid on every rebuild
is bloat; "Bloat is the enemy." An unbounded, all-day-growing body re-fetched
and re-split each turn violates "Lean and fast" (VISION.md:27) and the waste
lens (VISION.md:33). The fix stays in the diary handler/service, so it respects
extension-only growth (VISION.md:12-15) and keeps the tab observable via the
simulator.

## Suggested fix

1. Add `DiaryService.get_entry_tail(agent_id, date, max_chars, max_lines)`
   returning the fields the handler reads, computed in SQL without fetching the
   full body: `length(content) AS total_chars`,
   `length(content) - length(replace(content, char(10), '')) + 1 AS total_lines`,
   and `substr(content, -1200) AS tail`. A 1,200-char suffix is provably
   sufficient because the handler's window (last 12 lines, then last 1,200
   chars) is always a suffix of the whole content.
2. Switch `DiaryHandler.generate_interface` (`diary_handler.py:31`) to this
   method. Leave `get_entry()`, `list_entries()` and `append_diary()` full so
   storage and the `list_diary` command stay lossless.
3. Verify by observation (agent.md rule #1): in `python -m cli_service.server -s`,
   append many `write_diary` entries, then confirm successive `[Diary]` renders
   are byte-identical to before (same tail, same "N lines, M chars total"
   marker) while each turn no longer transfers the whole body. Run
   `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
