# [P1] Failed LLM/chat turns are not recorded in agent run stats

- Status: done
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
Fixed in `core/agent/runner.py` (`AgentRunner.run`): wrapped the turn in
`try/except/finally` so `tracker.record_run` is called on every path. Timings,
`provider`/`model`/`usage`, `wait_seconds` and `agent` are tracked in locals;
the `except` captures `f"{type(exc).__name__}: {exc}"` into the new `error`
field, closes any open chat/harness timer, then re-raises the original error.
The `finally` writes `status="failed"` on exceptions and `"completed"` on
success; the whole telemetry write stays best-effort (catch + log) so it can
never mask the primary failure. Also corrected `harness_duration_ms` to wrap
command handling + past-action recording (the old t3/t4 pair measured ~0ms).

Added an observation in `tests/sim_observe.py` (#083 block, following the #076/
#082 runner-capture pattern): a forced `chat()` failure is re-raised and still
produces exactly one run row with status=failed and the error text, while a
normal turn still records status=completed. Verified via
`python3 tests/sim_observe.py` (exit 0, OBSERVE SESSION COMPLETE):
`#083 failed-turn run rows: 1 status=['failed'] error=['RuntimeError: forced chat failure for #083'] llm_ms=[0.01] agent=['i083-run-stats']`
`#083 normal-turn run rows: 1 status=['completed'] error=[None]`

Core change was unavoidable here: the bug is in the frozen runner's telemetry
flow, not in any app, and extension-only app changes cannot emit run stats for
a failed chat turn. No dept-owned app dirs touched.

Commit: `fix: #083 record failed LLM/chat turns in agent run stats`
