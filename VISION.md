# Cognithor Vision (read this first, auditor)

Cognithor is a **tab-state agent harness with a universal LLM gateway**.
An agent's whole world is its open tabs; every turn the world is rebuilt
from `generate_interface()`. Tool calls are brace-parsed text, so ANY model
— including small local ones with no tool-use API — can drive it. Time is
simulated (agent-own clock + alarms), memory is 3 built-in tiers (notes /
diary / past-actions), security is JWT + AES-256-GCM + optional SQLCipher.

## The one rule

**Growth is extension-first, not extension-only.** New capability = `apps/<id>/manifest.py +
handler.py` by default; `core/`, `api_service/`, and `endpoint/` change only through the
reviewed-core lane below.

**Reviewed-core policy (issue #353).** The freeze protects extension-shaped growth, but
security, authorization, runner/simulator parity, scheduling, and cross-cutting shared
helpers inherently live in core. Those change through the fix/gate lane:

1. apps remain the default growth surface;
2. security, runtime, and cross-cutting fixes may change core through the fix/gate lane;
3. every core change states why an app-shaped fix is insufficient (in the commit body);
4. shared helpers have an owner and a landing SLA — a filed request is not a landed helper;
5. an issue is `done` only when the behavior/helper is actually merged, never on filing.

Details: `agent.md` ("How this harness differs"), `Cognithor_APPS_PLAN.md`.

## Where this goes

- 20+ single-purpose apps composed through `_open_tabs` / `_update_tabs` /
  `_wait_seconds` into multi-step agent behavior (research loops, coding
  loops, scheduled routines).
- Every app human-drivable through the simulator (`python -m cli_service.server -s`):
  a human must always be able to step into the agent's shoes.
- Lean and fast: context is rebuilt every turn, so **every wasted token in
  `generate_interface()` is paid on EVERY turn**. Bloat is the enemy.
- Safe by default: `terminal` jailed, network calls capped, timeouts
  enforced, confirmations honored, no secrets in code.

## What good looks like (auditor's lens)

1. Security: unjailed shell, unbounded fetch, missing timeouts, secrets.
2. Drift: simulator vs production `AgentRunner` accepting different things.
3. Waste: verbose interfaces, untruncated listings, duplicate context.
4. Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement.
5. Vision breaks: anything pulling logic into core that belongs in an app,
   anything a human can't observe via the simulator.

File full spec: `agent.md` (Testing rules are binding), `Cognithor_DOC.md`,
`Cognithor_APPS_PLAN.md`, `BATCH-QUEUE.md`.
