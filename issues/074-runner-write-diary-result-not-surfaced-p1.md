# [P1] Runner consumes `write_diary` without surfacing result to the agent (simulator returns it)

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #manual)
- App/core paths:
  - `core/agent/runner.py:282-287` (`_handle_commands_in_order`: `write_diary` appends diary content, logs, sets `consumed=True`, but records no past action and injects no result into the response)
  - `core/agent/runner.py:514-519` (`_handle_note_diary_commands`: same behavior)
  - `sim_agent_service/simulator.py:703-715` (`_dispatch`: `write_diary` emits `{"type":"result","command":"write_diary","data":result}` from `diary_svc.append_diary(...)`, records assistant past action, and appends refreshed context)
  - `issues/052-notes-diary-commands-inconsistent-past-action-recording-p2.md` (related past-action trace inconsistency; does not cover in-turn result visibility)
  - `issues/063-runner-list-diary-result-not-returned-p1.md` (same runner-vs-simulator visibility pattern for `list_diary`)

## Problem
When an agent emits `{"command":"write_diary","content":"..."}` in production, `AgentRunner` performs the write and strips the command block but gives the agent no observable command outcome in the same turn:

```python
# core/agent/runner.py (both handlers)
elif command == "write_diary" and self.diary_svc is not None:
    content = cmd_obj.get("content")
    if content is not None:
        self.diary_svc.append_diary(agent_id, str(content), time_svc=self.time_svc)
        logger.info("Agent %s wrote diary entry", agent_id)
        consumed = True
```

The simulator, by contrast, surfaces the service result immediately and records it:
```python
result = diary_svc.append_diary(agent_id, content, time_svc=time_svc)
results.append({"type": "result", "command": "write_diary", "data": result})
...
past_actions_svc.record_action(agent_id, "assistant", json.dumps(result), time_svc=time_svc)
results.append({"type":"context","content":_ctx()})
```

As a result, production agents cannot directly observe success/failure details (e.g. returned status/date/entry metadata or service errors) for `write_diary` in-turn, while simulator-driven sessions can.

## Why it matters (vision link)
`agent.md` Testing rules: "The simulator is the contract... Every app human-drivable through the simulator (`python main.py -s`): a human must always be able to step into the agent's shoes." `VISION.md` requires behavior to be observable via the simulator. Command effects that are only visible in simulator outputs (or only inferable indirectly in production) break parity and make it harder to trust observed sessions/debugging.

## Suggested fix
Make `write_diary` outcomes observable in runner with parity to simulator, while keeping context lean (one session):
1. In `core/agent/runner.py`, capture the return value of `diary_svc.append_diary(...)` in both `write_diary` branches and provide a compact, structured in-turn signal to the agent (e.g. replace the consumed command block with a short JSON/text result snippet mirroring simulator `data` semantics, bounded in size).
2. Record a compact assistant past-action outcome for `write_diary` consistent with simulator and with `issues/052` guidance (avoid duplicating large content; prefer status/date/id/summary fields). Coordinate with final-response recording patterns to avoid noisy double-recording.
3. Keep write semantics, truncation discipline, and command stripping behavior intact; if `append_diary` raises or returns an error shape, surface that consistently.
4. Verify parity by observing the same `write_diary` command in `python main.py -s` and the production runner path: both should expose a clear success/error outcome for that turn.

## Builder notes
(leave empty; builder fills in what it did + commit)
