# [P0] No production entrypoint instantiates `AgentRunner` or exposes an agent run

- Status: open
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
