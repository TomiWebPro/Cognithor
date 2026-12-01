# [P2] notify post-execute tab replays the full outbox every turn and shows a stale count after `send`

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit (relay B, app `notify`)
- App/core paths: `apps/notify/handler.py:493-498` (count from `len(entries)`, one-to-two lines per outbox row), `:46`, `:513-516` (50-line cap only), `:335`, `:347`, `:424` (execute result already carries `outbox_count` + full `outbox`), `:476-517` (`generate_notify_interface`), `core/app/app_manager.py:957` (`refresh_interface` rebuilds every turn)

## Problem

A labelled `execute` writes the result into the tab via `_update_tabs`
(`handler.py:534-540`), and the tab is re-rendered on every context rebuild. The
success branch loops over **every** outbox row and prints `id`, status flag and
`message[:80]` (plus a `delivered=` line when present). `_MAX_INTERFACE_LINES`
caps line *count* only, so the rows the agent already received once in the
execute result are re-paid forever:

| Surface | Tokens (`cl100k_base`) | Paid |
|---|---:|---|
| Empty tab | 33 (dossier; 47 for the identical 133-char string) | every turn |
| After `send`, 1 queued | 58 | every turn |
| After `list`, 16 entries | **366** (1,111 chars, 20 lines) | **every turn** |
| After `flush`, 50 entries at display cap | **~1,528** (3,138 chars, 50 lines) | **every turn** |
| Proposed 3-row digest | **102** (349 chars, 8 lines) | every turn |

Separately, `_send` returns `outbox_count` but no `outbox` (`handler.py:329-337`),
so the tab's `Outbox:` line falls back to `len([])` and displays
`Outbox: 0 entry/entries` immediately after a successful `send` (live render:
`Queued: 3976dc5fe6`, `Queued notification 3976dc5fe6: hello from notify`,
`Outbox: 0 entry/entries`, while the execute result says `outbox_count: 1`).
Both symptoms share one root cause: the renderer derives displayed state from
the one-shot result's row list instead of the authoritative count, and renders
all rows.

## Why it matters (vision link)

`VISION.md:24-25`: "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy." `VISION.md:33`
names "untruncated listings" as Waste and `VISION.md:22-23` requires a human to
see the same state in the simulator — a tab that says 0 after a successful
queue is not that state. Not already filed: the dossier's 20 issue entries for
`notify` cover SSRF/credentials/timeouts/thread leaks/shared helpers (#100,
#171, #174, #190, #208, #262, #265, #271, #283, …), none covers this app's
post-execute tab. Peers #375/#389/#396/#410/#428 file the same replay class for
other apps; this is the `notify` instance.

## Suggested fix

In `generate_notify_interface()` (`handler.py:490-499`):

1. Use `result.get("outbox_count", len(entries))` for the `Outbox:` line, so a
   `send` result (which has no `outbox`) still shows the true count.
2. Render at most 3 rows (`id`, status flag, `message[:60]`), then one line
   `  ... N more in execute result; re-run with {"action":"list"} to refresh.`
3. Keep the full `outbox` in the one-shot execute result and in tab params
   (authoritative re-run source), and leave the `Queued:`/`Flushed:`/`Cleared:`/
   `Error:` branches and the empty-state hint untouched.

Optionally back the 3 with an admin-only `preview_entries` config entry
(default 3); settings cost zero context tokens. App-shaped only — no core or
`apps/_lib/` edit, no `execute()`, clamp, timeout or safety-policy change.
Measured 366 → 102 tok/turn at 16 entries (-264), ~1,528 → 102 at 50 entries;
0 for an empty or 1–2-row tab.

## Builder notes
post-execute tab replays bounded outbox + stale count fixed. batch-e1 65668e6.

