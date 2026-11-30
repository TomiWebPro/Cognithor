# [P0] No production entrypoint instantiates `AgentRunner` or exposes an agent run

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `core/agent/runner.py:95-274` — implements the production one-turn runner
  - `api_service/main.py:120-132` — mounts management routers only
  - `api_service/routers/agents_router.py:16-273` — agent CRUD/runtime/context, no run route
  - `cli_service/server.py:187-190` — `-s` launches the manual simulator
  - `issues/028-runner-write-diary-ignores-simulated-time-p0.md:56` — already records that no in-repo production construction sites exist

## Problem

The repository contains a usable `AgentRunner` library, but no API route, CLI command, worker, or scheduler path constructs it. The FastAPI service manages providers, agents, apps, tabs, memory, alarms, and settings; provider test routes make limited one-token gateway calls. The CLI's agent mode is a human-driven command simulator that never calls an LLM.

A user can configure an agent and inspect its state, but cannot submit a goal and make the production runner execute it. An external integrator must currently supply the entire execution surface.

## Why it matters (vision link)

`VISION.md:3-8` describes an agent harness that rebuilds world state, calls a model, and executes commands. Without a production entrypoint, the central product loop is unavailable to the API, CLI, and Cognithorin frontend. The simulator proves command semantics, not that an end user can run an agent.

## Suggested fix

API/runtime integration is core-unavoidable; this is not an app capability.

1. Add an owner-scoped `POST /agents/{agent_id}/runs` endpoint accepting a user goal and run options.
2. Persist the goal as a bounded user past action/world event before invoking a shared `AgentRunner` constructed from `app.state` services.
3. Return a `run_id` and support status, cancellation, and result retrieval.
4. Keep execution bounded and observable; stream events through the separate live-event-stream issue rather than blocking an HTTP request for the whole run.
5. Add a live integration test: create agent -> submit goal -> fake provider returns command -> app executes -> context/past actions persist -> run completes.
6. Add a CLI run command using the same service factory.

Non-duplication: #028 mentions the missing construction sites only as context for diary-time wiring. No existing issue owns the production execution surface.

## Builder notes

**What changed (issue 340).** Added the first production execution path. It
constructs the existing `AgentRunner` from `app.state` services (single runtime
— no second executor) and calls issue 341's bounded `run_loop`; the runner
records the submitted goal as a `user` past action so the first prompt contains
it, and command/app results then feed the following turns through the normal
tab/past-action rebuild.

**Files changed.**
- `api_service/agent_runs.py` (new): `build_agent_runner(state)` + bounded,
  thread-safe `AgentRunRegistry` (last 100 runs, cancellation flags).
- `api_service/routers/agents_router.py`: three authenticated routes + option
  validation/clamping and the worker-thread bridge.
- `api_service/main.py`: initialize `app.state.agent_run_registry` in lifespan
  (the router also lazily creates it for tests/alt apps).
- `api_service/api_documentation.md`: request/response contract + frontend
  `fetch` example.
- `tests/test_api_agent_run_endpoint_fix.py` (new).
- `core/agent/runner.py`: `record_user_event()` helper used by the endpoint
  (landed with the 341 runner commit).

**API contract.**
`POST /agents/{agent_id}/runs` — requires a JWT (`get_current_user`, same as
every per-agent route). Body:
```json
{"goal": "required string (<=4000)",
 "system_prompt": "optional (<=2000)",
 "max_turns": 6,
 "temperature": 0.7,
 "max_tokens": null,
 "timeout_seconds": 120}
```
`max_turns` clamped 1–12, `temperature` 0–2, `max_tokens` 1–8192,
`timeout_seconds` 1–300. Response 200:
```json
{"run_id": "...", "agent_id": "...", "goal": "...", "status": "completed",
 "cancel_requested": false, "error": null, "created_at": "...",
 "updated_at": "...", "turn_count": 2, "final_response": "...",
 "turns": [ ...per-turn run() results... ],
 "usage": {"input_tokens": 0, "output_tokens": 0, "cost": 0.0, "model": "..."},
 "elapsed_seconds": 3.4}
```
`status` ∈ `completed | max_turns | timeout | budget | cancelled | failed`.
Errors: 404 unknown agent/run, 409 paused agent, 422 missing/invalid `goal` or
numeric option, 500 provider/turn failure (run recorded as `failed`).

`GET /agents/{agent_id}/runs/{run_id}` returns the same record (404 unknown).
`POST /agents/{agent_id}/runs/{run_id}/cancel` sets the cooperative cancel flag
checked between turns (404 unknown; terminal runs are returned unchanged).

**Concurrency safety.** The blocking model/app work runs via
`run_in_threadpool`, so the event loop is not blocked. `run_in_threadpool`
copies the request context, including the DB middleware's connection that is
bound to the event-loop thread; the worker bridge clears that copied
`_request_cnx` handle and writes the goal inside the worker, so all SQLite
access uses connections opened/committed in the worker thread (avoids both the
sqlite thread check and an uncommitted write lock blocking the worker).

**Auth/ownership.** Consistent with the rest of the API: JWT required and a
404 for unknown agents. There is no per-user owner column on `AgentRecord`
(tracked separately as the #214 baseline), so no stronger ownership check is
possible without a schema change outside this issue.

**Not done.** No CLI `run` command and no SSE event stream; issue 340 allows
streaming via the separate live-event issue. The synchronous REST endpoint is
the minimal production/frontend path.

**Tests/evidence (offline, fake provider, no network).**
`python3 -m pytest tests/test_api_agent_run_endpoint_fix.py -q` → 6 passed:
route registration + JWT dependency; goal → two-turn tool loop where the
second prompt asserts the first tool result is visible, goal persisted as a
`user` past action, run retrievable via GET; 404/422/409 paths; `max_turns`
clamping; cancellation + unknown run id; and a regression that pins the
worker's event-loop SQLite connection is detached. Combined regression with
341 and the existing runner/API baselines:
`python3 -m pytest tests/test_agents_runner_multi_turn_fix.py
tests/test_api_agent_run_endpoint_fix.py
tests/test_core_parity_two_turn_world_smoke.py
tests/test_core_parity_saved_context_smoke.py
tests/test_core_runner_redundant_first_context_save_baseline.py
tests/test_api_agent_status_pause_invisible_baseline.py
tests/test_api_agents_world_flags_unobservable_baseline.py
tests/test_api_rest_writes_past_actions_baseline.py
tests/test_api_agent_ownership_ignored_baseline.py -q` → 32 passed.

**Commit.** `fix: 340 authenticated agent run endpoint` — `313c97e`.

