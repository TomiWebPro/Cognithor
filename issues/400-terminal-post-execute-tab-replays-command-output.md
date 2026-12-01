# [P2] terminal post-execute tab replays command output every turn (~525–2,760 tok)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/terminal/handler.py:65` — `_MAX_RENDER_LINES = 120` (applied **per stream**)
  - `apps/terminal/handler.py:494-507` — `_render_stream()` appends every stdout/stderr line to the tab verbatim, up to 120 lines each
  - `apps/terminal/handler.py:535-554` — `_update_tabs` persists the capped streams in tab params
  - `core/app/app_manager.py` — `generate_interface()` re-runs on every context rebuild, so the tab text is re-paid every turn
  - Contrast: empty tab is 118 tok (dossier), so this cost appears only after execute and persists for the life of the tab.

## Problem

A successful terminal command returns stdout/stderr in the execute result once,
then the tab re-sends the same text on **every** subsequent turn. The 4,000-char
cap installed for #004 bounds the payload but does not stop the replay, and the
120-line render limit is applied separately to stdout and stderr, so up to 240
lines can be replayed.

Measured on this checkout with the scanner encoder (`cl100k_base`) and real
`generate_terminal_interface()` renders:

| Surface | Tokens | Paid |
|---|---:|---|
| Empty tab | 118 (dossier; 121 with a short label) | until first execute |
| `echo hello` → tab | 61 | every turn |
| `cat` 40 lines / 2,080 chars → tab | **525** (2,520 chars, 51 lines) | **every turn** |
| `ls -1` 120 entries / ~1,440 chars → tab | **804** (2,432 chars, 131 lines) | **every turn** |
| two streams at the 4,000-char cap → tab | **2,760** (9,062 chars, 205 lines) | **every turn** |
| same cases as execute result | 92 / 580 / ~2,740 | one-shot |
| past-action summary | 23–26 | one-shot |

A 40-line `cat` therefore costs ~525 tok/turn for text the agent already got in
a 580-tok result. Rendering at most 8 lines per stream plus one
`... (N more lines in execute result)` marker measures **183 / 143 / 333 tok**
for the three heavy cases — about **−342 / −661 / −2,427 tok per turn** — with
no loss of access: the full capped text stays in the execute result and in tab
params.

Not already filed: #004 is *done* and added the 4,000-char cap and compact
past-action summary; it did not change the per-turn tab replay. The terminal
issues #002/#069/#070/#179/#238 are security fixes, and #274/#295/#305 concern
request echoes, buffering and change impact. Peers #375/#377/#379/#389/#396/#399
file the same replay class for *other* apps; this is the terminal instance.

## Why it matters (vision link)

`VISION.md`: "every wasted token in `generate_interface()` is paid on EVERY
turn. Bloat is the enemy." A single open terminal tab after a routine `ls`
costs ~800 tok/turn — comparable to the whole app catalog — for output the
agent already received once. Pure ergonomics/token defect in an otherwise
sound, well-bounded app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/terminal/handler.py:494-507`, change `_render_stream()` to show at
   most 8 lines per stream (or lower `_MAX_RENDER_LINES` at `:65` to 8) and,
   when lines are elided, append one line
   `    ... (N more lines in execute result)`.
2. Do **not** change `_update_tabs` params (`:535-554`), the 4,000-char caps
   (`:416-418`), the execute result, the `$ command` / `Mode:` / `Workspace:` /
   `Output:` metadata lines (`:470-492`), the hint, error text or the empty-state
   hint (`:509-512`).
3. Verify with `python3 -m pytest tests/test_apps_terminal.py` and by rendering
   a 120-line `ls` tab: it should be ~143 tok with a 112-more-lines marker,
   while the execute result still carries the full capped output.

## Builder notes
post-execute tab replays 8 lines/stream instead of full output. batch-e1 65668e6.

