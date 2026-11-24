# [P1] Runner returns `command_results` only for diary commands; simulator returns it for every consumed command

- Status: open
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:309-312` (`visible_results` declaration, documented as mirroring the simulator's result payloads)
  - `core/agent/runner.py:266-268` (`command_results` added to the returned result only when `visible_results` is non-empty)
  - `core/agent/runner.py:477` and `:510` — the **only** two `visible_results.append(...)` sites (`write_diary`, `list_diary`)
  - `core/agent/runner.py:273-283` (`_record_command_outcome` writes past actions only, never `visible_results`)
  - `core/agent/runner.py:668-759` (`_do_execute` records a structured past action but returns no visible result)
  - `sim_agent_service/simulator.py:482,492,519,530,596,604,656,687,721,756,786,803,836,872,904,927,966` — 17 `{"type": "result", ...}` appends covering open/close/tabs/apps/execute/config/note/alarm/wait/diary

## Problem

The runner builds its returned `command_results` from `visible_results`, but
only two command branches ever append to that list:

```python
# core/agent/runner.py:309-312
visible_results: list[dict] = []   # "mirrors the simulator's result payloads"
...
# :477  write_diary
visible_results.append({"command": "write_diary", "data": result})
# :510  list_diary
visible_results.append({"command": "list_diary", "data": result})
```

A grep for `visible_results.append` in `runner.py` returns exactly those two
lines. The simulator, by contrast, emits a `{"type": "result", "command": ...,
"data": ...}` payload for every consumed command — including `execute`
(`:596`, `:604`), `config` (`:656`), note commands (`:687`, `:721`, `:756`,
`:786`), alarms (`:872`, `:904`) and `wait`/`wait_until` (`:927`, `:966`).

Concretely, for
`{"command":"execute","app_id":"list_directory","action":{"path":"."}}` the
simulator returns the handler's full result in-turn; `AgentRunner.run()`
returns `{"response": ""}` with no `command_results` because `_do_execute`
(`:668-759`) only writes a compacted past-action row. `_record_command_outcome`
(`:273-283`) has the same shape: it persists to `__past_actions__` only, so
`config`/`set_alarm`/`acknowledge_alarm`/`wait` outcomes are likewise absent
from the returned result.

#063 and #074 wired `visible_results` for `list_diary` and `write_diary`
only; this is the unfixed remainder of that parity work, not a repeat of
either. #178 concerns the `summary=` field on *stored past actions*, a
different observable channel than the returned `command_results`.

## Why it matters (vision link)

agent.md Testing rule #3 (lines 38-42): "`sim_agent_service/simulator.py`
`_dispatch` must always accept exactly what production `AgentRunner` accepts …
Any drift breaks a human's ability to step into the agent's shoes — treat that
as a P0 bug." VISION.md:22-23 requires a human to drive every app through the
simulator and see what the agent sees; VISION.md:32 names this exact drift.
An API observer stepping through production cannot see the in-turn result the
simulator shows, so the rehearsal is not faithful for app/config/alarm/wait
turns.

## Suggested fix

Core-local parity plumbing (no app dir changes): extend `visible_results` in
`core/agent/runner.py` to cover the remaining simulator result branches,
keeping each payload bounded and shaped exactly like the simulator's
`"data"` for the same command. Prefer defining the per-command result payload
once in `core/agent/command_input.py` and consuming it from both
`_handle_commands_in_order` and `_dispatch`, so a future #055-style addition
cannot re-diverge silently. Leave the existing `write_diary`/`list_diary`
entries and the past-action recording untouched. Observe in
`python -m cli_service.server -s` and a production-run trace that a disabled
app execute, a `config` update, and a `set_alarm` all yield the same
`command_results`/`result` entry in both paths.

## Builder notes
