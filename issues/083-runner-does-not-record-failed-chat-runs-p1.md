# [P1] Failed LLM/chat turns are not recorded in agent run stats

- Status: open
- Area: vision
- Found: 2026-11-17 by cognithor-audit
- App/core paths: `core/agent/runner.py:123-167`

## Problem
`AgentRunner.run()` records run telemetry only on the success path after command handling completes:

```python
t1 = time.perf_counter()
response, usage = self.endpoint_mgr.chat(...)
t2 = time.perf_counter()
...
try:
    self.endpoint_mgr.tracker.record_run(
        ...
        status="completed",
        started_at=now,
        completed_at=now,
    )
except Exception:
    logger.exception("Failed to record agent run stats for %s", agent_id)
```

If `endpoint_mgr.chat()` raises, or if downstream command handling/past-action recording raises before this block, no `record_run` entry is written. Failed or aborted turns therefore disappear from run history/stats, leaving gaps in timing, model/provider attribution, and failure observability.

## Why it matters (vision link)
Violates "anything unobservable via the simulator / human-observable operation" in spirit (VISION.md: simulator/human must be able to understand agent behavior) and undermines safe, diagnosable operation by hiding failures that consume time or external calls. Reliable per-turn accounting is needed to judge performance and regressions.

## Suggested fix
Refactor `AgentRunner.run()` to track timings/status in locals and record telemetry in a `finally` (or guarded `except` + re-raise) path. On exceptions, call `tracker.record_run` with `status="failed"` (and include any known provider/model/usage/duration fields available), then re-raise the original error. Keep recording best-effort (catch/log tracker write failures) so observability never masks the primary failure. Add a small observed/manual check showing a forced chat failure produces a failed run record.

## Builder notes
(leave empty; builder fills in what it did + commit)
