# [P1] Runner persists agent context without alarm notification banner

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit
- App/core paths: `core/agent/runner.py:76-92`

## Problem
`AgentRunner.run()` saves the agent's context to storage before prepending the `[Alarm Ringing!]` notification that is actually sent to the LLM:

```python
self.app_tab_mgr.advance_turn(agent_id, notes_manager=self.notes_manager)
ctx = self.app_tab_mgr.get_agent_context(...)
if self.agent_mgr:
    self.agent_mgr.save_agent_context(agent_id, ctx)

if alarm_notification:
    ctx = alarm_notification + "\n\n" + ctx if ctx else alarm_notification
```

As a result, `save_agent_context()` persists a context that omits triggered alarm lines, while the message built for inference (`context_text` / `content`) includes them. Any human/debug path that inspects the saved agent context will not observe the alarm state the agent was shown on that turn.

## Why it matters (vision link)
Breaks human/simulator observability of what the agent actually saw (VISION.md "Every app human-drivable through the simulator... a human must always be able to step into the agent's shoes" and "anything a human can't observe via the simulator"). It also creates drift between recorded context and delivered prompt/context.

## Suggested fix
In `AgentRunner.run()`, compose the final turn context in the same order the model receives it (including `alarm_notification` when present) before calling `agent_mgr.save_agent_context`. Keep a single source for the delivered context so persistence matches the prompt. Verify with a scripted simulator/runner observation path that a triggered alarm appears both in the LLM-bound context and in saved agent context for that turn.

## Builder notes
(leave empty; builder fills in what it did + commit)
