# [P2] `list_directory` post-execute tab replays 50 padded entry rows every turn (~1,059 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/list_directory/handler.py:157` — `entries = res.get("entries", [])`; rendered loop uses `entries[:50]`.
  - `apps/list_directory/handler.py:169` — `f"  [{ic}] {name:<30} {size_str:>10}"` pads each row to 40 chars; long names are not capped.
  - `apps/list_directory/handler.py:170-173` — omission line and `Next slice:` hint keep counts but do not bound the 50-row render.
  - `apps/list_directory/handler.py:14-26,203-209` — `_tab_params_for_result` persists the whole result (up to 200 raw entries) into `params.result` for labeled tabs.
  - `core/app/app_manager.py` — `generate_interface()` rebuilds the tab on every context turn.

## Problem

`MAX_LIMIT = 200` (`:11,51`) bounds the execute result, but the tab preview still
renders 50 padded rows for the life of the tab even though the agent already
received the full slice in the one-shot execute result. Measured with
`cl100k_base` using the real handlers on generated trees:

| Surface | Tokens | Paid |
|---|---:|---|
| Post-execute tab, 9 entries | 188 (617 chars, 18 lines) | every turn |
| Post-execute tab, 31 entries | 476 (1,678 chars, 40 lines) | every turn |
| Post-execute tab, 200 entries (max page, long names) | 1,059 (3,845 chars, 61 lines) | every turn |
| Execute result, 9 / 31 / 61 / 200 entries | 315 / 800 / 1,816 / 5,737 | one-shot |
| Past-action summary | 27–35 | one-shot |

With a 5-row preview the same tabs measure 136 / 138 / 193 tok (**−52 to −866
tok/turn**) while `Entries: N`, `Showing: ...`, `... and N more entries in this
slice` and `Next slice: run execute with offset=N (limit=200)` keep the full count
and next step observable. Adjacent open issues are different defects: #274 covers
the *request* path echo (`Requested path:` at `:135-136`), #011/#053 cover the
already-fixed *unbounded* result/tab blob, and #030 covers formatted size
fields. None bounds this 50-row render; no issue names `list_directory`
post-execute tab replay (the issue family #409/#410/#414 targets `code_grep`,
`code_outline` and `file_search` only).

## Why it matters (vision link)

VISION.md:24-25 — "every wasted token in `generate_interface()` is paid on EVERY
turn. Bloat is the enemy." ~1,059 tok/turn for a stale filename preview is
comparable to the whole 24-line app catalog. The same per-app fix pattern was
already filed for `file_search` (#414), `code_grep` (#409) and `code_outline`
(#410).

## Suggested fix

App-shaped, one session, no core or `apps/_lib/` edit: change `entries[:50]` to
`entries[:5]` at `apps/list_directory/handler.py:157`, leaving the result shape,
the 200-entry execute cap, omission accounting (`:170-171`), the `Next slice:`
hint (`:172-173`), the empty-state hint (`:182`), error messages and the path
guard untouched. Verify by observation: open `list_directory`, execute on a
30+ entry directory, confirm the rebuilt tab shows at most 5 `  [ ]` rows plus
`Entries: N` and `... and N more entries in this slice`, and that a small result
set renders exactly as before. Target: ≤200 tok post-execute tab.

## Builder notes
post-execute tab replays 5 rows; tab params compacted with entries_omitted. batch-e1 65668e6.

