# [P1] `AgentRunner` inline `close_tab` command does not record past-action result (simulator does)

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths: `core/agent/runner.py:525-536` (`_do_close_tab`), `sim_agent_service/simulator.py:442-452` (close command handling)

## Problem
When an agent response contains an inline `{"command":"close_tab","tab_id":"..."}` block, production `AgentRunner._do_close_tab` closes the tab (or logs a warning on failure) but never records an assistant past action describing the outcome:

```python
def _do_close_tab(self, cmd: dict, agent_id: str) -> None:
    tab_id = cmd.get("tab_id", "")
    if not tab_id:
        logger.warning("Agent %s sent close_tab without tab_id", agent_id)
        return
    try:
        self.app_tab_mgr.close_tab(tab_id)
        logger.info("Agent %s closed tab %s", agent_id, tab_id)
    except ValueError as e:
        logger.warning("Agent %s failed to close tab %s: %s", agent_id, tab_id, e)
```

The simulator's `close` dispatch records results/errors into `past_actions_svc` (and emits typed results into the observed command output), so the agent's persisted history and human-observable trace differ between harnesses. `open_app` inline handling in the runner *does* record a past action, making close inconsistent even within production behavior.

## Why it matters (vision link)
`agent.md`: "The simulator is the contract..." and state/history coherence matters because "State is tabs, not transcript" but `Past Actions` is a built-in memory tier rendered every turn. Drift in what gets recorded makes simulator observation unreliable and can change future agent behavior across harnesses.

## Suggested fix
In `core/agent/runner.py:_do_close_tab`, record an assistant past action on success (e.g. `{"tab_id": ..., "status": "closed"}`) and on error/missing-tab cases (matching the information surfaced by simulator close handling), consistent with `_do_open_app`'s recording pattern and `sim_agent_service/simulator.py` close branch. Keep payloads compact to avoid adding bloat to the per-turn context. Validate by observing a scripted/simulator-equivalent close flow so recorded history matches.

## Builder notes
- Worked by build/fix on 2026-11-17 (after clean `git merge main`, no conflicts).
- Selection: all older open P0s (#088 fetch_url DNS rebinding, #095 sqlite_query
  execution timeout, #099 python_sandbox builtins escape) have Suggested fixes
  confined to dept-owned app dirs (net/fs/dev), which the fix loop must never
  touch; #015 is gate-owned `apps/_lib/` + fs apps. This is the oldest open P1
  whose fix lives in fix-owned code (`core/agent/runner.py`).
- The suggested fix is already fully present in this worktree: `_do_close_tab`
  (`core/agent/runner.py:851-891`) records an assistant past action on all four
  outcomes (missing tab_id, success, tab-not-found, ValueError). Its payloads
  match `sim_agent_service/simulator.py::_handle_close` (`:202-213`) exactly:
  `{"error":"tab_id required"}`, `{"tab_id":...,"status":"closed"}`,
  `{"error":"Tab '...' not found"}`, `{"error":str(e)}` — compact, no bloat.
  The core change was unavoidable (the drift lived in the runner itself) and had
  already landed at checkpoint f83f747, but the status was never flipped.
  No new code change was warranted — re-editing correct code would only add risk.
- Verified via `python3 tests/sim_observe.py`, reading the full output: close
  flow reports `### close tab -> closed`, the session raises no exceptions and
  ends with `OBSERVE SESSION COMPLETE`. Simulator and runner close semantics
  agree; no dept-owned app dirs were touched.
- Commit: `fix: #021 close_tab past-action drift already fixed and verified`
