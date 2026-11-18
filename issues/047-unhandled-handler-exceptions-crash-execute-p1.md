# [P1] Unhandled `handler.execute()` exceptions crash runner/simulator execute paths

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/agent/runner.py:520-533` (`_do_execute` calls `handler.execute(action)` with no exception guard; failure can abort command handling/run)
  - `sim_agent_service/simulator.py:536-550` (execute branch calls `handler.execute(action)` with no exception guard; failure can abort `_dispatch`/interactive step)

## Problem
Both production and simulator execute app handlers without isolating unexpected handler exceptions:

```python
# core/agent/runner.py
result = handler.execute(action)
self.app_tab_mgr.process_tab_operations(result, agent_id)
... record past action ...

# sim_agent_service/simulator.py
result = handler.execute(action)
results.append({"type": "result", "command": "execute", "data": result, "app_id": app_id})
_process_tab_operations(result, services, agent_id)
... record past action ...
```

If a handler raises (bug, bad runtime state, unexpected I/O error not converted to a result dict), the exception propagates out of execute handling. In the runner this can abort the turn/command processing; in the simulator it can break the current dispatch/observation flow. No structured error result or assistant past-action record is produced for the failed execute in that case.

## Why it matters (vision link)
`agent.md` Testing rules: "The simulator is the contract... a human must always be able to step into the agent's shoes" and drift/observability failures are P0-class concerns; unhandled app exceptions make runs unobservable and fragile. `VISION.md` emphasizes safe, reliable, human-drivable behavior and that extension growth happens in apps — app faults must not take down the harness turn.

## Suggested fix
One-session fix aligning runner and simulator behavior (core/sim command-execute paths):
1. Wrap `handler.execute(action)` in `try/except Exception` in `core/agent/runner.py:_do_execute` and the simulator execute branch; convert failures into a compact, observable error result (e.g. `{"success": False, "error": "handler exception: ...", "app_id": ...}`) without claiming success or applying tab operations from a missing result.
2. Record the failure as an assistant past action (app-scoped, compact via existing `apps._lib.output.compact_for_past_action`/fallback pattern where appropriate) and, in simulator, append the error result plus refreshed context consistent with other failure paths.
3. Log the exception with stack/handler context for debugging but keep user/agent-visible output bounded. Ensure tab operations are only processed on a valid handler result.
4. Manually observe in `python main.py -s` with a deliberately failing handler case (or temporary repro) that the system reports a clear error and remains operable.

## Builder notes
Fixed both execute paths so an unexpected `handler.execute()` exception is isolated instead of aborting the turn (2026-11-18, build/fix).

- `core/agent/runner.py` `_do_execute`: wrapped `handler.execute(action)` in `try/except Exception`. On failure it logs the full trace (`logger.exception`), builds a compact structured result `{"success": False, "error": "handler exception: <Type>: <msg>" (msg capped at 300 chars), "app_id": ...}`, records it as an assistant past action with `summary="execute_handler_exception"`, and returns early — so `process_tab_operations` is never called on a result that was never produced.
- `sim_agent_service/simulator.py` execute branch: mirrored the same guard, appending the compact error `result` plus a refreshed `context` and recording the assistant past action, while skipping tab operations on the failure path. Added module-level `logging`/`logger` for the trace log.

Scope: core/sim only (outside dept-owned app dirs) — no core-API changes, no app-dir or `apps/_lib/` edits, no schema changes. The fix lives in the execute dispatch layer because both the runner and simulator call handlers unsafely at their shared boundary; app-local fixes would be impossible without touching dept-owned app dirs.

Verification (observe, don't assert): `python3 tests/sim_observe.py` ran to completion (exit 0, "OBSERVE SESSION COMPLETE", no tracebacks). Focused temporary repro registering a handler that raises `RuntimeError`: simulator returned types `['result','context']` with `{"app_id":"stage_digest","error":"handler exception: RuntimeError: deliberate handler fault for #047","success":false}`; runner recorded assistant past-action rows with `summary=execute_handler_exception` and the same compact content. Both paths stayed operable and observability was preserved.

Commit: `fix: #047 isolate handler exceptions in runner/simulator execute paths`
