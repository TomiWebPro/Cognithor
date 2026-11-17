# [P1] `config max_past_actions` has no upper bound, enabling context bloat

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:162-195` (`_handle_config_command`: enforces only `new_val < 3`)
  - `sim_agent_service/simulator.py:566-603` (sim `config` command: enforces only `new_max < 3`)
  - `core/past_action/past_actions.py` / `core/app/app_manager.py` (past actions are fetched/rendered into context using configured max)

## Problem
Both production `AgentRunner` and the simulator accept `{"command":"config","max_past_actions": N}` for agents allowed to change the value, but only reject values below 3. There is no upper bound or sanity cap.

Concrete checks:
- Runner (`core/agent/runner.py:176-189`): parses int, rejects `< 3`, then applies/stores any larger value.
- Simulator (`sim_agent_service/simulator.py:579-601`): rejects `< 3` or disallowed agents, then applies any larger value and uses it for subsequent trimming/context.

An agent (or a human driving the simulator) can therefore set an extremely large `max_past_actions` (e.g. millions), causing excessive past-action retrieval/rendering work and large prompt/context payloads rebuilt every turn.

## Why it matters (vision link)
`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Unbounded history windows directly inflate per-turn context size and cost, and can degrade responsiveness or make runs impractical to observe. Safe-by-default operation also implies protecting the harness from accidental self-DoS via unbounded settings.

## Suggested fix
Extension-leaning fix with aligned behavior in runner and simulator (one session):
1. Define and enforce a reasonable maximum (e.g. a constant like `MAX_PAST_ACTIONS_CAP`, or derive from existing context/policy constraints) in both `core/agent/runner.py` config handling and the simulator `config` command path; reject or clamp out-of-range values with a clear, observable error/result message.
2. Keep the existing minimum (`>= 3`) and permission checks unchanged; ensure the stored/effective value used for trimming and context assembly never exceeds the cap.
3. Optionally surface the allowed range in config-related feedback so behavior is transparent to humans in `python main.py -s`.
4. Add/adjust no heavy tests; verify by direct simulator observation that oversized values are bounded/rejected consistently in both paths (preserves runner/simulator contract).

## Builder notes
(leave empty; builder fills in what it did + commit)
