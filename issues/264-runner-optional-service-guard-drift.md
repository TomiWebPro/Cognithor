# [P0] Runner silently drops 8 recognized commands when an optional service is absent; simulator emits explicit errors

- Status: open
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/agent/runner.py:36-41` — `notes_manager`, `diary_svc`, `alarm_svc` are optional constructor args
  - `core/agent/runner.py:386`, `:409`, `:430`, `:453` (note commands), `:484`, `:508` (diary), `:542`, `:578` (alarm) — availability guard is folded into the `elif` condition
  - `core/agent/runner.py:685-695` — `if consumed: ... continue`, else `i = end` leaves the raw JSON block in `response`
  - `sim_agent_service/simulator.py:703-706`, `:734-737`, `:771-774`, `:812-815`, `:848-851`, `:872-875`, `:903-906`, `:951-954` — each emits `{"type":"error","data":{"error":"... not available"}}` for the same inputs
  - Contrast: open #239 covers rejection branches *after* a service is entered; done #195 covers missing-field rejections. Neither names the `and self.<svc> is not None` guard conditions.

## Problem

Eight commands are recognized on both paths, but production stops recognizing them
when their backing service is not wired:

```python
# core/agent/runner.py:386 (same shape at :409, :430, :453, :484, :508, :542, :578)
elif command == "create_note" and self.notes_manager is not None:
    ...

# simulator.py:703-706
elif command in ("create_note",):
    if not notes_manager:
        err = {"error": "Notes manager not available"}
        results.append({"type": "error", "data": err})
```

When the service is absent the runner branch is skipped entirely, `consumed`
stays `False`, and the generic gate at `runner.py:685-695` takes `i = end`:
the original command JSON is left verbatim in `response`. `run()` then persists
that residual as a free-form assistant past action, which is re-rendered in
`__past_actions__` on every later turn. The simulator instead consumes the
block, returns a bounded error and records a matching outcome.

Observed for all eight: `create_note`, `edit_note`, `reset_note_lifetime`,
`delete_note`, `write_diary`, `list_diary`, `set_alarm`, `acknowledge_alarm`.
The error strings already exist on the simulator path (`"Notes manager not
available"`, `"Diary service not available"`, `"Alarm service not available"`)
but are unreachable in production.

## Why it matters (vision link)

`agent.md:38-42` (Testing rule 3) is binding: `_dispatch` must accept exactly
what `AgentRunner` accepts and drift is a P0 bug. `VISION.md:32` names
simulator/production divergence directly, and `VISION.md:22-23` requires a
human to be able to step into the agent's shoes. A rehearsal that returns a
clean error while production emits raw command text as a durable past action
is two different worlds for the same input — the human's simulation is not
faithful, and the junk past action is also per-turn context waste
(`VISION.md:24-25`).

## Suggested fix

Core-local, no app-dir changes:

1. Enter every recognized branch on service availability *independent* of the
   `elif` condition; inside the branch, if the service is absent, emit the same
   bounded error the simulator emits.
2. Route those errors through the same outcome/result plumbing as #239
   (`_record_command_outcome` + `visible_results`) and consume the command
   block via `_drop_command_block`, so no raw JSON survives in `response`.
   Keep all success paths byte-identical.
3. Put the shared error payload in `core/agent/command_input.py` so simulator
   and runner cannot drift again; coordinate with open #239, which is adding
   the same builder for a disjoint set of rejection branches.
4. Observe with a runner constructed without notes/diary/alarm services and
   the same eight commands in the simulator: both must consume the block,
   surface the identical `"... not available"` error and leave no raw command
   JSON in `response` or `__past_actions__`. Run `tests/sim_observe.py` and read
   the full output.

## Builder notes

