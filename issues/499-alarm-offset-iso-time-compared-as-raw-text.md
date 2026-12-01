# [P1] Alarms with a non-UTC ISO offset are compared as raw text, so they fire hours early or late

- Status: done
- Area: vision
- Found: 2026-11-28 by cognithor-audit (issue-finder run)
- App/core paths:
  - `core/time/alarm_service.py:125` — `alarm_dt = datetime.datetime.fromisoformat(alarm_time)` — validation is timezone-aware.
  - `core/time/alarm_service.py:127-135` — only the `time_type="real"` branch reassigns `alarm_time` to a normalized UTC `converted.isoformat()`.
  - `core/time/alarm_service.py:136-149` — the default `time_type="agent"` branch validates `alarm_dt <= now` but then INSERTs the **raw, unnormalized** `alarm_time` string.
  - `core/time/alarm_service.py:152-159` — `check_alarms` due test is `WHERE alarm_time <= ?` with `now = self._time_svc.now().isoformat()` — a lexicographic TEXT compare.
  - `core/time/scheduler.py:69-76` — the 1-second daemon repeats the same raw-text due query across all agents.
  - `core/time/time_service.py:112-115,81-83` — `now()` derives from `_agent_epoch` and `.isoformat()` normally ends in `+00:00`; any offset-bearing stored value is compared against that literal.
  - `api_service/routers/alarms_router.py:46-53` — `POST /agents/{id}/alarms` passes the caller's `time` straight through.
  - `core/agent/runner.py:616-651` and `sim_agent_service/simulator.py:930-971` — both dispatch paths pass the model's `time` through `core/agent/command_input.py:220-231` (`normalize_alarm_time` is just `str(value)`), so both inherit the bug identically.

## Problem

`set_alarm` parses the supplied ISO string with `fromisoformat` (correctly honoring an offset) to decide whether the alarm is in the past, but stores the original string unchanged. Due-ness is then decided by SQLite TEXT ordering against `TimeService.now().isoformat()`, which carries `+00:00`. A timezone-aware validation and a lexicographic persistence comparison are not the same clock.

Observed with the exact code:

```
stored raw : 2026-11-28T12:00:00+02:00   (12:00 +02:00 = 10:00 UTC)
now string : 2026-11-28T10:30:00+00:00
SQL  "alarm_time <= now"        -> False   (text "12..." > "10...")
correct instant comparison      -> True    (10:00 UTC <= 10:30 UTC)
```

The alarm that should ring at 10:00 UTC does not fire until the agent clock reaches 12:00 UTC — two hours late. A negative offset fails the other way: `2026-11-28T07:00:00-05:00` (12:00 UTC) sorts below an 11:00 UTC `now` and fires about an hour early, even though the `alarm_dt <= now` past-check correctly accepted it as future. `Z`-suffixed and microsecond-precision inputs have their own ordering quirks for the same reason. Reachability is not restricted to the API: a model can emit `{"command":"set_alarm","time":"2026-11-28T12:00:00+02:00"}` on either dispatch path, and the shared normalizer keeps the offset verbatim.

## Why it matters (vision link)

`VISION.md:7-8` — "Time is simulated (agent-own clock + alarms)" and "Time is cognition here"; `agent.md:23` — "`[Alarm Ringing!]` prepends context". An alarm that is accepted as valid but rings at the wrong simulated instant is cognition that silently fails: the agent never receives the ringing banner at the intended turn, and there is no tab row or cause line showing the offset was mis-handled. `VISION.md:22-23` requires a human to be able to step into the agent's shoes via the simulator; because both paths share `AlarmService`, rehearsing the very same command reproduces the wrong timing rather than exposing it. Normalizing the stored wire format is unavoidable here: `AlarmService` is the sole owner of the alarm table, and neither dispatch path may edit its rows directly.

## Suggested fix

One session, in `core/time/alarm_service.py` (state explicitly why the "core is frozen" rule yields: this is a storage-format correctness fix in the only owner of the alarm table, not a new capability):

1. In `set_alarm`, canonicalize **before** the INSERT for both `time_type` branches: convert an offset-aware `alarm_dt` to UTC, then persist `alarm_dt.isoformat(timespec="seconds")`. Preserve the existing past-time rejection and the `real`-branch ratio conversion.
2. In `check_alarms` (`:152-159`) and `scheduler._tick` (`:69-76`), compare parsed `datetime` values rather than raw strings — or compare against a canonical, fixed-precision, UTC sort key written by step 1. Adding an index on the canonical column is optional; keep the existing `agent_id`/`triggered` scoping and `rowcount`-guarded trigger update intact.
3. Keep the 500-char message cap (#310), the bounded banner (#204/#215) and the daemon's trigger semantics (#301/#342) unchanged — this fix is only about *when* the alarm is due.
4. Verify by observation, not assertion (`agent.md:27-42`): with `python -m cli_service.server -s`, set an alarm at a `+02:00` offset, read the `__time__` tab, advance the simulated clock past the true UTC instant and confirm the `[Alarm Ringing!]` banner appears then (not two hours later). Repeat with a negative offset and with `time_type:"real"`. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

