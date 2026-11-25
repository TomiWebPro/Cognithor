# [P1] Fresh `[Alarm Ringing!]` banner emits an unbounded number of uncapped alarm lines

- Status: done
- Area: waste
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/time/alarm_service.py:23-39` — `build_alarm_notification`, fresh branch at `:32-39` (no count cap, no message truncation)
  - `core/time/alarm_service.py:51-67` — `collect_alarm_notification`; `:61` calls `check_alarms` which has no `LIMIT` (`:126`)
  - `core/agent/runner.py:117` and `:127-128` — banner prepended to the model prompt **and** saved with the turn context
  - `sim_agent_service/simulator.py` — same shared builder, so the simulator renders the same unbounded banner
  - Contrast `core/time/time_handler.py:10-11` (`_PENDING_ALARM_CAP = 10`, `_PENDING_MSG_CAP = 80`) and `:75-85`, which already bound the *same* alarms in the `__time__` tab

## Problem
The freshly-fired alarm banner has no bound at all:

```python
# core/time/alarm_service.py:32-39
if fresh:
    alarm_lines = ["[Alarm Ringing!]"]
    for a in fresh:                                   # no count cap
        msg = a.get("message", "") or "(no message)"  # no length cap
        alarm_lines.append(f"  {msg} (id={a['id']})")
    alarm_lines.append('  Acknowledge: {"command": "acknowledge_alarm", "alarm_id": "..."}')
    alarm_lines.append("")
    return "\n".join(alarm_lines)
```

`check_alarms()` returns every due alarm with no `LIMIT`, so N alarms firing together produce N full lines. Production clamps a `set_alarm` message to 500 chars (`core/agent/runner.py:541`) but the banner does not cap it further, and the simulator path does not clamp at all (`sim_agent_service/simulator.py:906`). Observed with 30 due alarms carrying 400-char messages: a single turn's prompt is decorated with ~12.6k chars / 33 lines before any other context. A model can re-trigger this in successive turns by setting many alarms, and the whole block is re-rendered into the saved context too.

This is a different surface from the done issues: #076 stopped *previously*-fired alarms from being re-bannered every turn; #114 bounded the `__time__` tab's pending-alarm list; #102/#148 clamp the `set_alarm` message input. None bounds the fresh-burst banner itself.

## Why it matters (vision link)
VISION.md:33 — "Waste: verbose interfaces, untruncated listings, duplicate context." VISION.md:24-25 — context is rebuilt every turn, so every wasted token is paid on EVERY turn. The `__time__` tab is deliberately capped at 10 rows / 80-char messages for exactly this reason; the alarm banner bypasses that cap on the very turn alarms matter most.

## Suggested fix
In `build_alarm_notification`, bound the `fresh` branch the same way `TimeHandler` bounds pending alarms: render at most 10 alarm lines, truncate each `message` to 80 chars with an ellipsis, and append a single `... (N more alarms firing)` line. Reuse the `_PENDING_ALARM_CAP` / `_PENDING_MSG_CAP` constants (or a shared pair in `core/time/`) so the banner and the `__time__` tab cannot drift apart. A core edit is unavoidable here: the alarm service is a built-in harness tier (not an app), and this function is already the single shared source of truth for both the runner and simulator paths — capping at either caller would reintroduce drift. Verify with one simulator observation (open time tab → set several alarms → advance clock → read the ringing banner) and confirm the banner and pending list use the same cap.

## Builder notes

Fix-dept run on `build/test` (second issue this run; sibling #203 was the
oldest open P1 waste/drift issue). Did not touch #239 or #220 (another run
committed them in this same worktree while this run was in progress), any
dept-owned app dir, `apps/_lib/`, `README.md`, `BATCH-QUEUE.md` or `queues/`.

What changed:
- `core/time/alarm_service.py`: added shared `ALARM_NOTICE_CAP = 10` and
  `ALARM_MSG_CAP = 80`; `build_alarm_notification`'s fresh branch now renders
  at most 10 alarm lines, truncates each message to 80 chars (`…`), and emits
  one `... (N more alarms firing)` line for the rest. The acknowledgement hint
  and the compact `previous` reminder branch are unchanged (#076/#116 intact).
- `core/time/time_handler.py`: the `__time__` tab now imports those same
  constants instead of redefining its own copies, so the banner and the pending
  list can no longer drift on the caps (issue #114 behavior unchanged).
- Single shared builder means the production runner and simulator observe the
  same bounded banner — no per-caller cap, no new drift.

Verification (observe, don't assert):
- Direct observation with 15 fresh alarms carrying 400-char messages:
  banner is 13 lines (header + 10 capped lines + `... (5 more alarms firing)`
  + acknowledge hint), messages render at 80 chars + ellipsis, ids `a00`–`a09`
  present and `a14` absent; `time_handler` reports the same 10/80 caps.
- `python3 tests/sim_observe.py` → EXIT 0 through `OBSERVE SESSION COMPLETE`,
  no exceptions or new drift.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed (baseline 3,
  no new failures). `test_core_time_bounded_pending_smoke.py`,
  `test_core_alarm_window_state_smoke.py`,
  `test_core_time_window_residue_smoke.py` → 14 passed, 1 xfailed (the
  pre-existing #076 mixed-banner xfail).

Code fix commit: `6de05e2f3718090852926c0c07161da8ea472d39` —
`fix: 204-alarm-ringing-fresh-banner-unbounded`.

