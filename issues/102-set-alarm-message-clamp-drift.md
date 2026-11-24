# [P1] set_alarm message clamped to 500 chars in runner but not simulator (state drift)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `core/agent/runner.py:323` (`message = str(cmd_obj.get("message", "") or "")[:500]`)
  - `core/agent/runner.py:592` (same clamp in legacy handler)
  - `sim_agent_service/simulator.py:744,750` (`message = item.get("message", "")` — no clamp)
  - `core/time/alarm_service.py:71-75` (`set_alarm` stores message verbatim)

## Problem
Fix #094 made `message` optional and, in the runner, added a `[:500]` clamp "so a long model echo cannot bloat the alarm row." The simulator's `set_alarm` branch stores the message verbatim. Verified: a 900-character `message` produces a 500-character stored alarm via the runner but a 900-character stored alarm via the simulator. The truncated text is what later surfaces in `[Alarm Ringing!]` context (`runner.py:68-72`), so the same agent intent yields different alarm state and different observable context depending on which path ran it. #094 only required that `message` be optional; it did not establish symmetric stored-state behavior.

## Why it matters (vision link)
`agent.md:40-43` — simulator is the contract; the same command must produce the same state. VISION.md:32 drift is P0-class (filed P1 here because impact is limited to long alarm messages).

## Suggested fix
Make the clamp symmetric: define one shared `MAX_ALARM_MESSAGE_CHARS` used by both the runner branches and the simulator's `set_alarm` branch (prefer a shared module constant so future changes cannot re-diverge), or drop the runner clamp and enforce the cap inside `alarm_svc.set_alarm`. Verify by observing both paths store the same message length for a >500-char message.

## Builder notes

Fixed symmetrically with one shared cap constant (build/test). Took the
"shared module constant used by both branches" option from the suggested fix;
no `apps/_lib/` helper is needed (gate owns it), so no `_lib` request filed.

- `core/agent/command_input.py` — added `MAX_ALARM_MESSAGE_CHARS = 500` next to
  the other shared command caps (`MIN_PAST_ACTIONS` / `MAX_PAST_ACTIONS_CAP`).
  Both the production runner and the simulator already import this module, so
  the constant cannot re-diverge.
- `core/agent/runner.py` — the `set_alarm` branch now clamps with
  `[:MAX_ALARM_MESSAGE_CHARS]` instead of the literal `[:500]`; observable
  outcome `message` stays the same 500-char value that is stored.
- `sim_agent_service/simulator.py` — the `set_alarm` branch now applies the same
  `[:MAX_ALARM_MESSAGE_CHARS]` clamp to the string message before calling
  `alarm_svc.set_alarm` and before building the result/past-action payload.
  Guarded with `isinstance(message, str)` so non-string behavior is untouched —
  that is the separately-tracked #148, deliberately left open.

Observed: `tests/test_core_parity.py::test_set_alarm_message_clamp_same_state`
now XPASSes (both paths store a 500-char message for a 600-char input), while
the #148 non-string and #155 missing-time parity tests remain XFAIL — scope
stayed limited to the length clamp. No core-side `str()` coercion added.

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures. No `apps/_lib/`, README, BATCH-QUEUE or queue edits.

Commit: `fix: 102-set-alarm-message-clamp-drift`
