# [P2] Diary past actions carry `[__diary__]` role label in runner but not simulator (drift)

- Status: done
- Area: drift
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `sim_agent_service/simulator.py:711-714` (`write_diary` `record_action`, no `app_id`)
  - `sim_agent_service/simulator.py:740-743` (`list_diary` `record_action`, no `app_id`)
  - `core/agent/runner.py:371-375` (`write_diary`, `app_id="__diary__"`)
  - `core/agent/runner.py:396-404` (`list_diary`, `app_id="__diary__"`)
  - `core/past_action/past_actions.py:192-196` (renderer turns `app_id` into a role-label suffix)

## Problem

The same `write_diary` / `list_diary` command rebuilds into different
`__past_actions__` text in the two paths. Production records the action with
`app_id="__diary__"`; the simulator records the same JSON with no `app_id`.
The renderer does:

```python
display = a.summary if a.summary else a.content
if a.app_id:
    role_label = f"{role_label} [{a.app_id}]"
```

So production rebuilds as `HARNESS [__diary__]: {"success":true,...}` while
the simulator rebuilds as `HARNESS: {"success":true,...}` for the identical
command. The extra `[__diary__]` token is paid on every subsequent turn.

`git blame` shows the runner's `app_id="__diary__"` on `write_diary` was added
by commit `fdcb1ae` (2026-11-18, fix #074); the simulator branches are older.
The #074 and #055 builder notes describe adding the `app_id` for observability
but never check the simulator side, so the regression went unnoticed.

## Why it matters (vision link)

VISION.md:32 — "Drift: simulator vs production `AgentRunner` accepting
different things." `agent.md:39-43` makes the simulator the contract for a
human stepping into the agent's shoes; what the agent sees in
`__past_actions__` must be identical in both paths. This is also a small
per-turn context bloat (VISION.md:24-25).

## Suggested fix

Align the two paths. Prefer adding `app_id="__diary__"` to the simulator's two
`past_actions_svc.record_action(...)` calls (`simulator.py:712-714` and
`:740-743`) so both surface diary provenance — this keeps the observability
gain #074 deliberately introduced. (Removing it from the runner would also
align them but would undo #074's intent.) One smoke per path via
`tests/sim_observe.py`: drive `write_diary` and `list_diary`, then read
`__past_actions__` with your own eyes and confirm identical role labels.
Frozen-core change (`core/agent/runner.py` and/or `sim_agent_service/`) is
unavoidable here; it is a two-line observability fix, not new app logic.

## Builder notes
Added `app_id="__diary__"` to the simulator's two diary `record_action`
calls (`write_diary` and `list_diary`) in `sim_agent_service/simulator.py`,
matching `AgentRunner`'s provenance so both paths rebuild the same
`HARNESS [__diary__]` role label (keeps #074's observability gain).

Observed both paths side by side on fresh temp DBs: simulator and runner
tails both read `HARNESS [__diary__]: {"success": true, ...}` and
`HARNESS [__diary__]: {"entries": ...}`.

Verification: `python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
21 passed (same as pre-fix baseline, no new failures).

Commit: `fix: 164-diary-past-actions-role-label-drift`
