# [P2] notify post-execute tab replays up to 50 outbox rows every turn (~1,550 tok)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/notify/handler.py:494-498` — the success renderer loops every outbox entry (id + status flag + `message[:80]`, then `delivered_at`)
  - `apps/notify/handler.py:534-540` — `_update_tabs` stores the whole result, including the full `outbox`, in tab params
  - `apps/notify/handler.py:483-484` — `generate_notify_interface()` reads that result back on every rebuild
  - `apps/notify/handler.py:513-516` — the 50-line guard still leaves ~25 rows re-paid each turn
  - `apps/notify/handler.py:476-517` — `generate_notify_interface()`, re-run by `core/app/app_manager.py` on every context build
  - Contrast: empty tab is 33 tok (dossier `audits/apps/_dossiers/notify.md:11`)

## Problem

After a successful `send`/`list`/`flush`, the tab renders the entire outbox
list — one or two lines per entry — for as long as the tab stays open. Those
rows were already delivered once in the execute result, so the agent pays for
them again on every subsequent turn. Measured on this checkout with the scanner
encoder (`cl100k_base`) and real `generate_notify_interface()` renders:

| Scenario | Empty tab | Post-execute tab | Execute result | Past action |
|---|---:|---:|---:|---:|
| 12 short entries | 33 tok | **584 tok** (1,570 chars, 30 lines) | ~1,263 tok | 6 tok |
| 50 entries, 100-char messages | 33 tok | **1,550 tok** (3,129 chars, 50 lines) | 6,613 tok | 6 tok |
| Same, compact preview (proposed) | 33 tok | **250 tok** (13 lines) | unchanged | unchanged |

`_MAX_INTERFACE_LINES = 50` (`:46`) means the guard at `:513-516` truncates the
display but not the cost: ~25 entry lines plus a "... 57 more lines truncated"
marker are still rendered every turn. A top-3 preview plus one line
`  <N> more outbox entries in execute result; re-run list to inspect` renders
at a constant 250 tok — about **-1,300 tok/turn** at the cap, -397 for the
typical 12-entry case — with no loss of information (the complete list stays in
the execute result and in tab params).

This is the notify instance of an established replay class, not a duplicate:
existing notify issues are safety/drift (#100, #171, #174, #190, #208, #262,
#265, #271, #283, #297), config-secret leaks (#252, #255) or shared-store
re-parsing (#296). The same per-turn tab defect in other apps is #389
(feed_reader), #400, #409, #410, #411, #412, #414, #427, #428, #429 and #430.

## Why it matters (vision link)

VISION.md: "every wasted token in `generate_interface()` is paid on EVERY turn.
Bloat is the enemy." A single routine flush leaves a ~1.5k-tok/turn tab — more
than the whole app catalog — replaying rows the agent already read once. Pure
agent-ergonomics/token defect in an otherwise sound app.

## Suggested fix

One session, app-shaped, no core or `apps/_lib/` edit:

1. In `apps/notify/handler.py`, change the success rendering of
   `generate_notify_interface()` (`:490-498`) to emit at most 3 outbox entries
   (id + status flag + `message[:60]` + `delivered_at`), then append one line:
   `  <N> more outbox entries in execute result; re-run list to inspect`.
   Keep the `Outbox: N entry/entries` count line (`:493`).
2. Leave the Queued / Flushed / Cleared / error / not-executed branches
   (`:486-489`, `:500-511`) and the 50-line guard (`:513-516`) unchanged.
3. Optionally expose `preview_outbox` (default 3) in
   `apps/notify/manifest.py` `config_schema` and read it in `execute()`/pass it
   to `generate_interface()` so admins can tune this at zero context cost.
4. Do **not** change `execute()`, the execute result, `_update_tabs` params,
   the field/flush/queue caps, clamps, timeouts, error strings or the safety
   policy — only the rendered tab.
5. Observe in `python -m cli_service.server -s`: open, `send`, `flush` a dozen
   entries, confirm the rebuilt tab is ~187 tok with the digest + top 3 while
   the execute result still carries all rows and a later `list` still works.

## Builder notes
post-execute tab replays 3 outbox rows + outbox_count. batch-e1 65668e6.

