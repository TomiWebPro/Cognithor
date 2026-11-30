# [P0] `AgentRunner` stops after one LLM turn and never continues after tool results

- Status: open
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `core/agent/runner.py:95-274` — one context build, one `EndpointManager.chat()` call, one command-dispatch pass
  - `core/agent/runner.py:175-186` — model response is dispatched synchronously, then the run ends
  - `endpoint/manager.py:59-104` — gateway returns only the final provider response
  - `apps/workflow/handler.py:145-242` — workflow fan-out only opens tabs

## Problem

`AgentRunner.run()` sends one model message, executes any command blocks in that response, saves state, and returns. It does not call the model again after observing app results. Tool output becomes visible only if some external caller starts another turn.

This is a command dispatcher, not an autonomous observe/think/act loop. Multi-step work depends on the model emitting every command in one response without seeing intermediate results.

## Why it matters (vision link)

`VISION.md:19-21` promises apps composed into multi-step research, coding, and scheduled behavior. A real agent loop must feed tool results back into the next model turn, stop on completion or failure, and remain bounded. Without that, the system cannot reliably recover from errors or use one tool's output to choose the next tool.

## Suggested fix

Core-unavoidable runtime work, shared with the simulator contract.

1. Extract a bounded turn loop around context build -> model call -> command dispatch -> state rebuild.
2. Add explicit limits for turns, tokens/cost, wall-clock time, consecutive failures, and writes requiring approval.
3. Define stop conditions: no commands, explicit completion, budget exhaustion, cancellation, or unrecoverable failure.
4. Feed compact command results and refreshed context into the next model turn; do not replay full transcripts.
5. Emit run events for every phase and preserve simulator parity for each accepted command form.
6. Observe a fake-provider run that must perform at least two dependent tool calls and then stop.

Non-duplication: #313 covers the inert `_wait_seconds` hint. It does not make the runner re-enter the model after a tool result.

## Builder notes
