# [P2] reminder.check reports fired count as `reminder_count`, contradicting its own `reminders` list

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/reminder/handler.py:266-267` — `reminders` is built from `_list_reminders(...)` but `reminder_count` is set to `len(fired)`
  - `apps/reminder/handler.py:209` — the sibling `list` action correctly uses `len(reminders)`
  - `apps/reminder/manifest.py:61` — output contract: `reminder_count` = "Number of reminders returned"

## Problem

`_check_reminders` returns a `reminders` list of every reminder-owned alarm
(limited to 25) but labels the count of that list with the number of *fired*
alarms instead:

```python
# apps/reminder/handler.py:258-267
result = {
    ...
    "fired": fired,
    "fired_count": len(fired),
    "reminders": _list_reminders(ctx, agent_id, limit, now)["reminders"],
    "reminder_count": len(fired),          # <-- should be len(reminders)
    ...
}
```

With 1 fired and 1 still-pending reminder, the result carries `reminders` with
2 entries, `fired_count: 1`, and `reminder_count: 1`. The manifest promises
"Number of reminders returned", and `list` obeys that promise
(`handler.py:209`). `check` does not: the two counts disagree with each other
and with the list, for every check that has both due and pending reminders.
An agent reading only the scalar fields concludes it has one reminder, skips
cancelling the pending one, or re-lists on the next turn. This is a wrong
observation in the tool result, not a style nit. No existing issue mentions
`reminder_count`; #324 covers a different `check` defect (firing all agent
alarms) and #266 covers message length in the tab.

## Why it matters (vision link)

`VISION.md:4-5` — an agent's whole world is its tabs/rebuilt results, so a
scalar that contradicts the same result's list is a wrong world state.
`VISION.md:22-23` — a human stepping into the simulator sees the same
mismatch and cannot tell which field is authoritative. `VISION.md:31-33`
lists drift as a first-class audit concern.

## Suggested fix

One session, app-shaped, `apps/reminder/handler.py` only:

1. At `:266-267`, build the reminders list once (`reminders =
   _list_reminders(ctx, agent_id, limit, now)["reminders"]`) and set
   `"reminder_count": len(reminders)`, leaving `"fired_count": len(fired)`
   and `past_action_summary` unchanged.
2. Do not change the manifest, the tab renderer, or any core service. No new
   output key is needed.
3. Observe via `python -m cli_service.server -s`: set a short reminder, let it
   fire, set a second future reminder, run `check`, and confirm `reminder_count
   == len(reminders) == 2` while `fired_count == 1`. Run
   `tests/test_apps_reminder.py` (it already asserts `fired_count`, so add a
   local assertion on the two counts before finishing).

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.

