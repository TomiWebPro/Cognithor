# [P2] reminder / cron_job render full uncapped alarm messages every turn, duplicating already-capped __time__ rows

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/reminder/handler.py:329` — `f"  Due: {f.get('message', '')}  at {f.get('fired_at', '')}"`
  - `apps/reminder/handler.py:339-342` — per-reminder loop emits `r.get('message', '')` untruncated
  - `apps/reminder/handler.py:27-30` — `_DEFAULT_MAX_MESSAGE = 300`, `_MAX_MAX_MESSAGE = 2000`, up to 100 reminders; `:33` only caps *lines* (`_MAX_INTERFACE_LINES = 50`)
  - `apps/cron_job/handler.py:289-290` — fired job `Message:` rendered untruncated; `:37` `_MAX_MESSAGE = 2000`
  - `core/time/time_handler.py:10-11`, `:78-85` — the same underlying alarms are capped to 10 rows × 80 chars in the always-open `__time__` tab (done #114)

## Problem

Reminder rows are ordinary `agent_alarms` rows, so each message is already
rendered — bounded to 80 chars — in the persistent `__time__` tab. The
`reminder` app then re-renders the identical message at full length in its own
interface, and `cron_job` does the same for fired job messages. Neither
interface has a character cap; only the line count is bounded:

```python
# apps/reminder/handler.py:339-342
for r in reminders:
    flag = " (fired)" if r.get("triggered") else ""
    lines.append(f"  {r.get('alarm_id', '')} {r.get('message', '')}{flag}")
    lines.append(f"    due={r.get('due_at', '')}")
```

`_list_reminders` is called with `_MAX_INTERFACE_LINES // 2` = 25 rows, each
occupying two lines, so a default configuration can put ~25 × 300 = 7,500
characters (~1.9k tokens) per turn into this one tab. At the allowed maximum
(100 reminders, 2,000-char messages) that reaches ~50,000 characters (~12.5k
tokens) per turn before the global compaction budget discards the whole tab —
making it useless rather than bounded. Every token is paid on every context
rebuild because app tabs are reconstructed from their params each turn.

## Why it matters (vision link)

`VISION.md:24-25` — context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid every time; bloat is the enemy. `VISION.md:34`
also warns about duplicate context. This is literally the same message shown
twice, once capped and once uncapped, and it grows with alarm count. A human
reading the rebuilt tab cannot tell which copy is authoritative
(`VISION.md:35`).

## Suggested fix

App-shaped, no core edits:

1. In `generate_reminder_interface`, cap both message sites (`:329` and
   `:339-342`) to the same 80-char preview `__time__` uses, with a `(N chars)`
   marker; keep the full text in storage, `execute` results and `list`
   actions.
2. Apply the same one-line cap to `generate_cron_job_interface`'s fired
   `Message:` at `apps/cron_job/handler.py:289-290`.
3. If a shared `preview/sanitize_text` helper has landed in `apps/_lib/`, use
   it via the sanctioned import; otherwise keep the cap app-local and record a
   request in `proposals/_lib-requests.md` — builders must not edit
   `apps/_lib/` (COORDINATION.md:24).
4. Observe in `python -m cli_service.server -s`: set a reminder and a cron job
   with a long message, open both tabs, advance several turns and READ the
   rebuilt context. The message must appear once capped in `__time__` and as a
   matching short preview with a hidden-length marker in each app tab, with no
   growth across turns. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

