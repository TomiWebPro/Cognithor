# [P2] `wait_until` with empty-string `time` yields different errors in simulator vs runner (drift)

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:813-817` (`target = item.get("time", "")`; `if not target` → `time required for wait_until`)
  - `core/agent/runner.py:466-471` (`target_str = cmd_obj.get("time")`; `if target_str is None`)
  - `core/agent/runner.py:494-500` (`fromisoformat("")` raises → `Invalid time format: `)

## Problem

For `{"command":"wait_until","time":""}` the two paths disagree:

- Simulator: `target = ""` is falsy → `{"error": "time required for wait_until"}`
- Runner: `target_str = ""` is **not** `None`, so it falls through to
  `fromisoformat("")`, which raises, producing `{"error": "Invalid time format: "}`

Both payloads are persisted as assistant past actions (`simulator.py:848-849`,
`runner.py:499-500`), so the agent sees a different error depending on which
path it is driven through. #007 covers the missing-`time` crash and #155
covers the inverse `set_alarm` case (runner records, simulator omits); neither
covers a *falsy but present* `wait_until` time.

## Why it matters (vision link)

VISION.md:32 — simulator vs production drift. `agent.md:39-43` requires the
simulator `_dispatch` to accept and surface exactly what `AgentRunner` does so
a human can step into the agent's shoes. A differing error message is an
observable divergence in the rebuilt context.

## Suggested fix

In `core/agent/runner.py:468`, change the `if target_str is None:` guard to a
falsy check (`if not target_str:`) so the empty-string case takes the same
"time required" branch as the simulator, while keeping the existing `str(...)`
coercion for non-empty values. Then drive `{"command":"wait_until","time":""}`
through `tests/sim_observe.py` and the runner path with a human observer and
confirm both emit the identical error payload and past-action row.

## Builder notes
Changed `core/agent/runner.py` `wait_until` guard from `if target_str is None:`
to `if not target_str:` so a falsy-but-present `time` (e.g. `""`) takes the
same "time required for wait_until" branch as the simulator's `if not target`.
Both paths now emit the identical error payload and past-action row via
`_record_command_outcome`. Verified: `python3 tests/sim_observe.py` exit 0;
`pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
21 passed (no new failures). Commit: `fix: 165-wait-until-empty-time-error-drift`.
