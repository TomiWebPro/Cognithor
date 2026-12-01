# [P1] Handler-exception `execute` emits a refreshed context in the simulator but not in the runner

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:608-630` — on `handler.execute()` exception: bounded error result at `:619-623`, assistant past action at `:625-629`, then `results.append({"type":"context","content":_ctx()})` at `:630`. `_ctx()` also persists `agent.last_context` via `:202-207`.
  - `core/agent/runner.py:766-799` — identical bounded error result (`:781-785`) and identical past action (`:786-792`), but the branch returns at `:799` with **no** context payload.
  - `core/agent/runner.py:253-258` — `command_results` is assembled only from `visible_results`; this branch never appends to it.
  - `core/agent/runner.py:206-212` — the end-of-turn context save is a separate, later step; it does not produce an in-turn `{"type":"context"}` row in `command_results`.
  - Contrast: #047 made a handler fault non-fatal on both paths; #180 mirrored only the error *result* payload; #229/#239 cover other execute/open/close rejection branches. None names this branch's missing context row.

## Problem

Patch any installed app's handler to raise `RuntimeError("boom")`, then drive the same command through both paths.

Simulator result sequence (observed):

```
[{"type":"result","command":"execute","data":{"success":false,
  "error":"handler exception: RuntimeError: boom","app_id":<id>}},
 {"type":"context","content":<rebuilt world>}]
```

Production `AgentRunner.run()` returns:

```
{"response": "", "command_results":[<the same bounded error result>]}
```

The human rehearsing the fault sees a fresh world snapshot that the production model never receives in that turn. The two branches are otherwise line-for-line mirrors (same 300-char error clamp, same `summary="execute_handler_exception"` past action), which makes the single missing `context` append at `runner.py:799` a clean, isolated divergence.

## Why it matters (vision link)

agent.md rule 3 (binding): "The simulator is the contract ... `_dispatch` must always accept exactly what production `AgentRunner` accepts ... Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." VISION.md:22-23 requires every app to be human-drivable through the simulator; VISION.md:35-36 names anything a human cannot observe as a vision break. Here the observable result sequence itself differs.

## Suggested fix

A core change is unavoidable — the divergence lives in the two dispatch branches, not in an app. Pick one contract and apply it to both:

1. In `core/agent/runner.py`'s handler-exception branch, append the same `{"type":"context","content":...}` row to `visible_results`, built with the canonical context builder already used at `:208`; **or**
2. Remove the sim-only append at `sim_agent_service/simulator.py:630` if in-turn context rows are not part of the production contract.

Do not change the bounded error result or the past action — those already match. Verify by observation with `tests/sim_observe.py`: force a faulting handler and confirm the simulator and a direct `AgentRunner.run()` produce the same result sequence.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

