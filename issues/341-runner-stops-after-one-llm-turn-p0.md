# [P0] `AgentRunner` stops after one LLM turn and never continues after tool results

- Status: done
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

**What changed (issue 341).** `core/agent/runner.py` now exposes a bounded
`run_loop()` around the existing one-turn `run()` primitive. `run()` keeps its
exact old shape/behavior (one context build, one `EndpointManager.chat`, one
dispatch pass) and now additionally returns a bounded `usage` dict
(input/output tokens, cost, model) so the loop can enforce a token budget
without re-reading the tracker. The loop re-enters `run()` while the previous
turn dispatched commands; each new turn rebuilds the prompt from live tabs and
the compact past actions the previous turn recorded (the app/past-action layer
already truncates results), so tool output reaches the model without replaying
a transcript.

**API contract (Python, no HTTP).**
`AgentRunner.run_loop(agent_id, system_prompt="", temperature=0.7, max_tokens=None, max_turns=6, max_seconds=120.0, max_total_tokens=None, max_consecutive_failures=3, should_cancel=None) -> dict`

Returned dict: `status` (`completed` | `max_turns` | `timeout` | `budget` |
`cancelled`), `turns` (per-turn `run()` results), `turn_count`,
`final_response`, `usage` (aggregated), `elapsed_seconds`.

Stop conditions: a turn with no parsed/consumed command is the final answer;
`max_turns` reached; wall-clock `max_seconds` (checked between turns; the
provider client's own HTTP timeout bounds a single call); input+output tokens
at/over `max_total_tokens`; `should_cancel()` true; `max_consecutive_failures`
consecutive provider/turn exceptions (the last exception is re-raised so the
caller sees the real cause). No second runtime and no simulator-contract
change: all command forms still funnel through the existing
`_handle_commands_in_order` / `_do_execute` / `_do_open_app` / `_do_close_tab`.

Approval-required writes were intentionally not added as a second gate: app
handlers already own their confirmation/policy semantics and the loop does not
bypass them. Cost is bounded through the provider's reported usage.

**Files changed.** `core/agent/runner.py`; test
`tests/test_agents_runner_multi_turn_fix.py`.

**Tests/evidence (offline, fake provider, no network).**
`python3 -m pytest tests/test_agents_runner_multi_turn_fix.py -q` → 6 passed.
The scripted endpoint asserts the *next* prompt contains the previous tool
output (`alpha-note` notice, then `beta-diary-output` diary entry) and the run
stops at the final answer after 3 dependent turns; further cases pin the turn
cap (3 turns, 4th scripted reply never consumed), immediate completion with no
command, cancellation, token budget, transient-failure retry and the
consecutive-failure re-raise. Regression: the existing one-turn callers
(`tests/test_core_parity_two_turn_world_smoke.py`,
`test_core_parity_saved_context_smoke.py`,
`test_core_runner_redundant_first_context_save_baseline.py`) still pass.

**Commit.** `fix: 341 bounded multi-turn agent loop` — `0c73c69`.

