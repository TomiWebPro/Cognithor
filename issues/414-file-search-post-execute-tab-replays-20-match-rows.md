# [P2] `file_search` post-execute tab replays 20 match rows every turn (~748 tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (relay node A)
- App/core paths:
  - `apps/file_search/handler.py:13` — `_PERSIST_MATCH_CAP = 20` (persistence cap).
  - `apps/file_search/handler.py:60-73` — `_compact_result_for_tab_params` stores 20 full match dicts plus `matches_omitted`.
  - `apps/file_search/handler.py:231-243` — the interface renders every stored row as a full absolute path + size, one line each.
  - `apps/file_search/handler.py:246-254` — omission/compaction lines keep counts but do not bound the render.
  - `core/app/app_manager.py` — `generate_interface()` rebuilds tabs on every context turn.

## Problem

`_PERSIST_MATCH_CAP = 20` was introduced for issue #065 to stop *unbounded* tab
params, but it also became the render budget. A completed search persists and
re-renders 20 full absolute paths for the life of the tab, even though the agent
already received all matches in the one-shot execute result.

Measured with `cl100k_base` using the real handlers on generated trees:

| Surface | Tokens | Paid |
|---|---:|---|
| Post-execute tab, 30 matches | 698 (1,569 chars, 29 lines) | every turn |
| Post-execute tab, 60 matches / long paths | 748 (2,210 chars, 30 lines) | every turn |
| Execute result, 50 matches / long paths | 2,702 | one-shot |
| Past-action summary | 26 | one-shot |

With a 5-row preview the same tabs measure 218 and 238 tok (**−480 to −510
tok/turn**) while `Matches: N` and `... and N more matches` keep the full count
observable. Adjacent open issues are different defects: #274 covers *request*
echo (`Query:`/`Root:`), #004/#015 cover *unbounded* result blobs; neither bounds
this 20-row render. No issue names `file_search` post-execute tab replay.

## Why it matters (vision link)

VISION.md:24-25 — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." ~700 tok/turn for a stale filename preview is
comparable to the whole 24-line app catalog. The same per-app fix pattern was
already filed for `code_grep` (#409) and `code_outline` (#410).

## Suggested fix

App-shaped, one session, no core or `apps/_lib/` edit: lower `_PERSIST_MATCH_CAP`
from 20 to 5 in `apps/file_search/handler.py`, leaving the result shape,
`matches_omitted` accounting, `params_compacted` note, empty-state hint, execute
caps and path guard untouched. Verify by observation: open `file_search`, run a
30+ match search, confirm the rebuilt tab shows at most 5 `  [ ]` rows plus
`Matches: 30` and `... and 25 more matches`, and that a small result set
renders exactly as before. Target: ≤250 tok post-execute tab.

## Builder notes
post-execute tab replay capped; persist cap 20->5. batch-e1 65668e6.

