# [P2] query_reformer re-renders up to 20 full rewrite rows in its tab every turn

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/query_reformer/handler.py:505-517` (`success_lines` renders `rows[:20]`, each `[strategy] query — reason`, plus a `Next:` handoff)
  - `apps/query_reformer/handler.py:486-523` (`generate_query_reformer_interface`, truncated only at `_INTERFACE_LINES = 50`)
  - `apps/query_reformer/handler.py:562-570` (`_update_tabs` persists the full `reform_state` including all report rows)

## Problem
After one execute, the app's tab re-renders **every** rewrite row on **every**
context rebuild. `generate_query_reformer_interface` slices `rows[:20]` at
`handler.py:507` and emits a full `[strategy] <query> — <reason>` line per row;
the stored report holds up to 40 rows (`max_rows`, default 40). The entire report
was already delivered once in the execute result — the tab re-emits a copy with
no new information.

Measured with `tiktoken cl100k_base` (same counter as `scripts/app_audit.py`):
- empty tab: **58 tok** / 234 chars / 6 lines (dossier `_dossiers/query_reformer.md`);
- post-execute tab with 20 realistic rows: **1,075 tok** / 5,549 chars / 26 lines;
- same tab with only 3 rows: **225 tok** / 1,060 chars / 9 lines;
- execute result for a 20-deadend run (40 rows): 2,516 tok — one-shot.

So ~1,075 tokens/turn are paid indefinitely after a single reformulate, where
the only actionable content is the top rewrite + the `Next:` handoff.

## Why it matters (vision link)
`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted
token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy."
A 20-row echo in a per-turn tab is exactly that; the row volume is already
summarized by the `Rewrites: N` header line (`handler.py:498-499`).

## Why this is not a duplicate
Existing per-turn-bloat issues target different mechanisms: #075 (ephemeral
interface persistence), #230 (`(persistent tab)` tag in the assembler), #199/#242
(note bodies / tab labels), #267 (dead CW section), #378 (repo-map result echo).
The `query_reformer` issues already on file (#159, #196, #206, #261, #270, #287,
#312, #233) are shared-helper and dangling-handoff-id items; none names this
app's `rows[:20]` tab rendering.

## Suggested fix
App-shaped, no core edit: in `generate_query_reformer_interface`
(`apps/query_reformer/handler.py:507`), render only the top 3 rows
(`rows[:3]`) instead of `rows[:20]`; keep the `Rewrites: N` count header and the
`Next:` handoff. Optionally expose the display cap as an admin-only config
setting (zero context tokens) rather than a literal. Measured effect: tab drops
from 1,075 to 225 tokens, saving ~850 tokens/turn, with no loss of volume
information. Verify by rendering a populated `reform_state` and re-counting the
interface tokens; run `python3 -m pytest tests/test_apps_query_reformer.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
