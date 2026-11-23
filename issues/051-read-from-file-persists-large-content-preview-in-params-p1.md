# [P1] read_from_file persists full content_preview (up to 4KB) into tab params on every execute (waste)

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `apps/read_from_file/handler.py:9-20,84-111`
  - `apps/_lib/output.py:1-70` (helpers available but not used for persisted params)

## Problem
`read_from_file.execute()` stores the full bounded preview and metadata into the tab’s persisted params via `_update_tabs`, which keeps a large string (`content_preview`, up to ~4KB) in `agent_open_apps.params` each time the file is read. The interface also renders from that stored result. This repeats data in storage and contributes to context growth pressure over time (and is inconsistent with “bloat is the enemy”).

Concrete refs:
- `apps/read_from_file/handler.py:9-20`: `preview, truncated, total_chars = truncate_text(content, max_chars=_MAX_CONTENT_CHARS)` with `_MAX_CONTENT_CHARS = 4000`.
- `apps/read_from_file/handler.py:96-111`: builds `stored = {k: v for k,v in result.items() if not k.startswith('_')}` and writes it into `params.result` for the tab; this includes `content_preview` (and `char_count`, etc.).
- `apps/read_from_file/handler.py:72-83,84-94`: interface prefers `params.result.content_preview`/fields — so persisted preview is the source of truth shown later.

## Why it matters (vision link)
VISION.md: “context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy.” Persisting multi‑KB previews per read increases stored state size and can inflate rebuild/token costs when many tabs/results accumulate.

## Suggested fix
One-session, app-shaped:
1. Cap persisted preview more aggressively (e.g. `_MAX_PERSISTED_PREVIEW_CHARS = 800–1200`) and add `content_preview_persist_truncated: true` when shortened for storage; keep `char_count`/`line_count`/`size_*` accurate.
2. Optionally store only a short excerpt plus a note (“open/read again to refresh preview”) to minimize per-turn waste; ensure the interface still communicates truncation clearly.
3. (Inventive) Reuse `apps/_lib/output.compact_for_past_action`-style shaping for stored `params.result` (or add a small helper) so future apps don’t accidentally persist large blobs; document the pattern.

## Builder notes
- App-shaped fix in `apps/read_from_file/handler.py` only — no core, `apps/_lib/`, README, BATCH-QUEUE or queue edits. The issue's `content_preview` name is stale in this checkout: the persisted preview field is `content` (the windowed read result).
  - Added `_MAX_PERSISTED_PREVIEW_CHARS = 1000`. In `ReadFileHandler.execute`, the dict written into `_update_tabs` `params.result` now stores at most 1000 chars of `content`; when shortened it sets `content_preview_persist_truncated: True`. `char_count`, `line_count`, `size`, `offset`, `returned_chars` stay accurate. The `execute()` result returned to the agent/past actions is unchanged, so the human's current-turn observation is identical.
  - `generate_read_file_interface` surfaces the storage cap as `  (preview capped to 1000 chars for storage; re-run execute to refresh a longer window)` so a human reading the rebuilt tab knows the displayed excerpt is capped, not the whole requested window. Existing truncation/next-offset notes are preserved.
- Verified by observation, not assertion: a 3000-char read returned the full ~3000-char preview in `execute()` while the persisted tab result held exactly 1000 chars with the flag set and intact metadata; the rebuilt stored-result interface showed the cap note. `python3 tests/sim_observe.py` -> exit 0, full READ session (`### write->read roundtrip: ... read_back='written by agent'`, `OBSERVE SESSION COMPLETE`), no handler exceptions. `python3 -m pytest tests/test_apps_file_search.py -q` -> 3 passed, no new failures vs the 3-passed baseline.
- Code fix commit: `7b2da1f` — `fix: 051-read-from-file-persists-large-content-preview-in-params-p1`.