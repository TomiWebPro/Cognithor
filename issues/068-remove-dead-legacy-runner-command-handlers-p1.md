# [P1] Dead legacy command handlers in `AgentRunner` duplicate and diverge from unified parser

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:170-389` (`_handle_commands_in_order`, current unified execution path used by `run`)
  - `core/agent/runner.py:392-441` (`_handle_config_command`, unused)
  - `core/agent/runner.py:443-554` (`_handle_notes_diary_commands`, unused)
  - `core/agent/runner.py:556-646` (`_handle_alarm_wait_commands`, unused)
  - `core/agent/runner.py:675-705` (`_handle_app_commands`, unused)
  - `agent.md:40-44` (runner/simulator command handling must remain aligned; drift is P0-class)

## Problem
`AgentRunner.run()` now dispatches commands exclusively through `_handle_commands_in_order`, but four older handler methods remain in the file and are not referenced by the active path:

```python
def run(...):
    ...
    response, wait_seconds = self._handle_commands_in_order(response, agent, agent_id)
    ...

def _handle_config_command(...): ...      # legacy
def _handle_notes_diary_commands(...): ...# legacy
def _handle_alarm_wait_commands(...): ... # legacy
def _handle_app_commands(...): ...        # legacy
```

These methods reimplement overlapping command logic with older assumptions (different scan strategies, parameter handling, and side effects) from before the unified ordered pass. Keeping them is dead weight in a hot/critical module and creates a real risk that future edits or accidental reuse reintroduce behavior that diverges from the simulator and the current runner contract.

## Why it matters (vision link)
`VISION.md` calls for lean, maintainable harness behavior and `agent.md` requires runner/simulator command parity ("simulator is the contract"). Dead duplicate protocol logic increases cognitive/load cost every turn the code is reasoned about and raises drift risk without providing capability.

## Suggested fix
One-session cleanup with no behavior change:
1. Confirm the legacy methods are unused in production code paths (search for references); if truly dead, remove `_handle_config_command`, `_handle_notes_diary_commands`, `_handle_alarm_wait_commands`, and `_handle_app_commands` from `core/agent/runner.py`.
2. Keep `_handle_commands_in_order` and supporting helpers (`_parse_json_block` or shared replacement per related issue, `_do_execute/_do_open_app/_do_close_tab`, `_find_note_tab`) intact.
3. If any helper is only used by removed code, remove it too; otherwise leave behavior identical. Manually sanity-check via `python main.py -s` that config/note/diary/alarm/wait/app commands still behave as before.

## Builder notes
Removed the four dead legacy handlers from `core/agent/runner.py`:
`_handle_config_command`, `_handle_notes_diary_commands`,
`_handle_alarm_wait_commands`, `_handle_app_commands` (288 lines).
Verified via repo-wide grep that none were referenced by any production path —
`run()` dispatches exclusively through `_handle_commands_in_order`. Kept all
shared helpers/imports still used by the active path (`_find_note_tab`,
`_parse_json_block`, `_do_execute/_do_open_app/_do_close_tab`,
`past_actions_error`, `normalize_*`), so no other code changed and behavior is
identical. `py_compile` clean; `sim_observe.py` observation matches baseline
modulo nondeterministic ids/timestamps; direct observation of the runner's
active path confirmed config/note/diary/alarm/wait commands still dispatch and
record past actions. No core behavior change (dead-code removal only).

Commit: `fix: #068 remove dead legacy AgentRunner command handlers`
