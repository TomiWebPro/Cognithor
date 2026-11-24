# [P1] Runner collapses app-command outcomes to summary labels while simulator shows the real error JSON

- Status: open
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:686-693` (`execute` denied), `:705-713` (no handler), `:782-790` (`open_app` success), `:793-800` (`open_app` error), `:806-842` (all `close_tab` outcomes) — each calls `record_action(..., summary=...)`
  - `sim_agent_service/simulator.py:481-497` (`open` / `close`), `:553-559` (execute denied), `:573-577` (no handler) — same outcomes recorded with **no** `summary`
  - `core/past_action/past_actions.py:192-196` (`display = a.summary if a.summary else a.content`)

## Problem
Both paths now record an assistant past action for the same app command, but the runner stores a short `summary` while the simulator stores the full JSON payload. Because `past_actions.py:192` renders `summary` *instead of* `content`, the production agent loses the details:

| Input | Simulator `__past_actions__` | Runner `__past_actions__` |
|---|---|---|
| `{"command":"open","app_id":"list_directory","params":{"path":"."}}` | `HARNESS: {"tab_id":"…","app_id":"list_directory","status":"opened"}` | `HARNESS [list_directory]: open_app` |
| `{"command":"close","tab_id":"does_not_exist"}` | `HARNESS: {"error":"Tab 'does_not_exist' not found"}` | `HARNESS: close_tab_error` |
| `{"command":"execute","app_id":"__nope__","action":{}}` | `HARNESS [__nope__]: {"error":"No handler registered for app: __nope__"}` | `HARNESS [__nope__]: execute_no_handler` |
| `{"command":"execute","app_id":"list_directory","action":{}}` (disabled app) | `HARNESS [list_directory]: {"error":"App 'list_directory' is not installed or not enabled for this agent"}` | `HARNESS [list_directory]: execute_denied` |

Concrete offender (`runner.py:686-693`):

```python
err = {"error": f"App '{app_id}' is not installed or not enabled for this agent"}
self.past_actions_svc.record_action(
    agent_id, "assistant", json.dumps(err),
    app_id=app_id,
    summary="execute_denied",     # <-- replaces the error text in every rebuilt context
    time_svc=self.time_svc,
)
```

The simulator equivalent (`simulator.py:553-559`) records `json.dumps(err)` with no summary, so the human rehearsing the same turn sees *why* it failed; the production agent sees only the word `execute_denied` on every subsequent turn. #040 fixed whether the outcome is recorded at all, but its suggested fix explicitly asked for "app_id-scoped, compact summary" — that summary now hides the payload it was meant to expose. #164 is the same class of drift for diary provenance, not for app commands. This is distinct from both.

## Why it matters (vision link)
agent.md Testing rule #3 (lines 38-42) is binding: "`sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts ... Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." VISION.md:32 names "Drift: simulator vs production `AgentRunner` accepting different things"; VISION.md:22-23 requires every app to be human-drivable in the simulator with the human seeing what the agent sees. Here the agent cannot see the failure reason the human can, so it cannot correct its own command.

## Suggested fix
Align the stored outcome provenance, preferring the simulator's full-payload form:
1. Drop the `summary=` (and, where the simulator omits it, `app_id=`) arguments from the runner's `open`/`close`/execute-error `record_action` calls listed above, so the error/success JSON renders in `__past_actions__` exactly as it does in the simulator. Keep the JSON bounded (these payloads are already small); do not use `summary` for structured outcomes.
2. If provenance labels are wanted, add the identical `app_id`/`summary` to the corresponding simulator branches instead — but do it on **both** paths in one session so parity is restored, and note the per-turn context cost of any added label.
3. Prefer a single shared helper for "app command outcome recording" used by both paths so a future #055-style addition cannot re-diverge silently.
4. Observe in `python -m cli_service.server -s` and a production-run trace: disabled app execute, missing handler, and invalid `open`/`close` leave the same rendered `__past_actions__` line in both.

## Builder notes

