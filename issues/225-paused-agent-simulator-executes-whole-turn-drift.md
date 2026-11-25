# [P0] Paused agent: production refuses the whole turn, simulator executes every command

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/runner.py:109-110` — `run()` rejects a paused agent before any work
  - `sim_agent_service/simulator.py:380-386` (`_dispatch` entry), `:1183` (dispatch call from `simulation_main`), `:1117-1147` (agent selection) — no status check anywhere
  - `agents_service/database.py:77,116,155-172,226` — `status` is a real, persisted, mutable agent field (`update_agent(..., status="paused")`)

## Problem

Production gates the entire turn on agent status:

```python
# core/agent/runner.py:106-110
agent = self.agent_mgr.get_agent(agent_id)
if agent is None:
    raise ValueError(f"Agent not found: {agent_id}")
if getattr(agent, "status", "active") == "paused":
    raise ValueError(f"Agent {agent_id} is paused — cannot execute")
```

`AgentRunner.run()` therefore never advances the turn, builds context, calls the LLM,
or dispatches a single command for a paused agent. The simulator has no equivalent
gate: `_dispatch()` (`simulator.py:380`) proceeds straight into the command loop, and
`simulation_main` selects and drives a paused agent at `:1117-1147` and calls
`_dispatch` at `:1183` without ever reading `agent.status` (the only `status` hits
in the file are command-result fields, e.g. `:258,271,322`).

Consequence: a human rehearsing a paused agent in `python -m cli_service.server -s`
sees a fully successful turn — tabs opened, alarms set, notes/diary written, past
actions recorded — that production will refuse outright. This is a whole-turn
tab-world divergence, not a wording difference, and it hits a valid reachable agent
state. It is the exact failure mode `agent.md`'s testing rule #3 forbids.

## Why it matters (vision link)

`agent.md:38-42` (binding): "`_dispatch` must always accept exactly what production
`AgentRunner` accepts … Any drift breaks a human's ability to step into the agent's
shoes — treat that as a P0 bug." `COORDINATION.md` hard rule 3 repeats "simulator is
the contract; simulator/runner drift = P0." `VISION.md:32` makes drift a first-class
audit lens; `VISION.md:22-23` requires the human to be able to step into the agent's
shoes. Here the simulator fabricates an entire turn production never performs.

## Suggested fix

Add the same gate to both simulator entry points so the two paths cannot diverge:

1. In `_dispatch` (or a shared helper), resolve the agent status and, if `"paused"`,
   emit one observable error row
   `{"type": "error", "data": {"error": f"Agent {agent_id} is paused — cannot execute"}}`,
   record it as an assistant past action, and return **before** `advance_turn`,
   context collection, or the command loop.
2. Apply the same check in `simulation_main` before `agent_id = agent.agent_id`
   (`simulator.py:1134`) so a paused agent is either refused at selection or driven
   through the identical gated `_dispatch`.
3. Optionally extract one `is_paused(agent)` predicate into `core/agent/command_input.py`
   and have `runner.py:109` and the simulator both call it, so the rule cannot drift
   again. Keep the success path byte-identical.

Observe in `python -m cli_service.server -s` with an agent whose `status="paused"`:
no tab/state changes, one error row, `__past_actions__` matching production's
refusal. No frozen-core change is needed for the simulator-side fix.

## Builder notes
Fixed 2026-11-25 on `build/test` (newest-first fix loop; #236/#234/#231/#228/
#227 are frozen-path or dept-owned and out of scope for this branch).

- `core/agent/command_input.py`: added shared `is_paused(agent)` and
  `paused_error(agent_id)` so production and simulator cannot drift on either
  the predicate or the message. `core/agent/runner.py` now calls both instead
  of its inline `getattr`/f-string — success path byte-identical.
- `sim_agent_service/simulator.py`: `_dispatch` resolves the agent's persisted
  status fresh from `agent_mgr` (like `run()` does) and, when paused, emits
  exactly one `{"type":"error","data":{"error": ...}}` row, records the user
  line plus that error as past actions, and returns **before** `advance_turn`,
  alarm collection, context rebuild or the command loop. `simulation_main`
  refuses a paused selection (and exits early if every agent is paused) so no
  context panel is built for it either.
- No `apps/_lib/`, `api_service/`, `endpoint/`, `README.md`, `BATCH-QUEUE.md`
  or `queues/` edit. `core/` + `sim_agent_service/` were edited together with
  this issue's Status flip, as the branch rule requires.
- Observed through `simulator._dispatch` (not asserted): active agent →
  `result`+`context`; paused agent → one `error` row, zero context rows, tab
  count unchanged, matching assistant past action; resumed agent → original
  success path. `AgentRunner.run()` on a paused agent raises the identical
  `ValueError` text.
- `python3 tests/sim_observe.py` exit 0; required
  `pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py
  -q` → 22 passed, no new failures; broader core parity smoke set → 24 passed.
- Commit: `fix: 225 paused-agent simulator/runner drift`.
