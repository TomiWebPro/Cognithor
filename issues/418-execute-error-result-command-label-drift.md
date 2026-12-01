# [P1] Runner relabels handler-produced `execute` errors as `command="error"`; simulator keeps `command="execute"`

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `core/agent/runner.py:761-772` (`label = "error" if "error" in result_data else "execute"`)
  - `sim_agent_service/simulator.py:658-663` (handler-exception branch) and `:671` (normal handler-result branch) — both hardcode `command="execute"`
  - `core/agent/command_input.py:384-395` (`command_result` builder shared by both paths; the label argument is the only difference)
  - Apps whose handler returns a truthy `{"success": False, "error": ...}` from `execute`: `apps/edit_file/handler.py:79`, `apps/csv_table/handler.py:179`, `apps/cron_job/handler.py:127`

## Problem

For the same `execute` command whose handler returns a dict carrying an `error` key, the two dispatch paths stamp different `command` labels on the identical payload:

```
# sim_agent_service/simulator.py:671
results.append({"type": "result", **_command_result("execute", result, app_id=app_id)})

# core/agent/runner.py:770-772
label = "error" if "error" in result_data else "execute"
visible_results.append(command_result(label, result_data, app_id=cmd_obj.get("app_id", "")))
```

Rehearsing `{"command":"execute","app_id":"edit_file","action":{...}}` where the handler reports a failure shows the human `command: "execute"` with `data.error=...`; the production API shows `command: "error"` with byte-identical `data`. The `app_id` wrapper was unified by #229 and result *presence* by #180/#239, but the label itself was never reconciled.

This is distinct from the dispatch-level denials fixed by #239 (`_do_execute` returning an error dict for a disabled/uninstalled app / no handler, `runner.py:835-861`) — those intentionally read as `command="error"` on both paths. The drift here is only for results that a real handler produced and returned.

## Why it matters (vision link)

`agent.md` Testing rule 3 (lines 38-42) is binding: `_dispatch` must accept exactly what `AgentRunner` accepts, and drift is a P0-class break of the human-simulation loop. `VISION.md:32` names simulator/production divergence directly and `VISION.md:22-23` requires a human to see what the agent sees. A rehearsal teaches the observer that failures arrive as an `execute` result; the deployed harness relabels them, so any consumer keying on `command` (frontend, downstream agent logic) cannot treat rehearsal and production traces alike.

## Suggested fix

Core-local, one session, no app-dir or `_lib` edit:

1. Make the runner match the simulator for *handler-produced* results: when `_do_execute` returns a handler result (including one with an `error` key), pass `"execute"` to `command_result` at `runner.py:770-772`. Keep the `"error"` label for `_do_execute`'s own denial dicts (`runner.py:835-861`), which already match the simulator's `{"type":"error"}` branches.
2. To avoid reintroducing the split, carry the label out of `_do_execute` rather than re-deriving it from the payload at the call site — e.g. have `_do_execute` return `(label, data)` with `("error", err)` for denials and `("execute", handler_result)` for real results, and use the same source in `simulator.py:658-671`.
3. Observe both paths with one failing handler call (`edit_file` missing `newString` per #413) and confirm the `command`/`data`/`app_id` triple is identical; run `tests/test_core_parity_rejected_payload_smoke.py` and read the full output.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

