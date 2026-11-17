# [P0] Runner processes command categories in fixed phase order, diverging from textual order and simulator

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/agent/runner.py:150-155` (`run` applies handlers sequentially: `_handle_config_command` -> `_handle_notes_diary_commands` -> `_handle_alarm_wait_commands` -> `_handle_app_commands`)
  - `core/agent/runner.py:187-225,241-336,338-410,455-491` (each handler scans the current response independently and strips consumed command blocks by category)
  - `sim_agent_service/simulator.py:351-360,401-930` (`_dispatch` extracts/receives commands and processes them in one loop in order of appearance, dispatching per command)
  - `sim_agent_service/simulator.py:312-349` (embedded command extraction preserves textual order)

## Problem
Production `AgentRunner` does not execute brace-delimited commands in the order they appear in the model response. Instead, `run()` applies command handling in fixed category phases:

```python
response = self._handle_config_command(response, agent)
response = self._handle_notes_diary_commands(response, agent, agent_id)
response, wait_seconds = self._handle_alarm_wait_commands(response, agent, agent_id)
response = self._handle_app_commands(response, agent_id)
```

(`core/agent/runner.py:150-155`). Each phase scans for and consumes only its own command types, so the effective execution order is "all config, then all notes/diary, then all alarm/wait, then all app open/close/execute" regardless of where those commands appear in the text.

The simulator processes commands in appearance order. For embedded/free-form input it extracts recognized command blocks in textual order (`_extract_embedded_commands`, `sim_agent_service/simulator.py:333-349`) and dispatches each item sequentially in `_dispatch`'s main loop (`sim_agent_service/simulator.py:401+`), so interleaved command types run in the order written.

This means mixed command sequences can produce different state transitions, side effects, and observability traces in production vs simulator. Example classes: an `execute` that depends on state before a later `create_note`/`write_diary` (or vice versa), `open_app`/`close_tab` interleaved with memory/time commands, or any case where later-visible tab/past-action ordering matters.

## Why it matters (vision link)
`VISION.md` / `agent.md` (Testing rules, binding): "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." and humans must be able to step into the agent's shoes. Semantic execution-order drift breaks reproducibility and makes simulator observations untrustworthy even when individual commands are "supported" (P0 drift).

## Suggested fix
Unify command execution ordering between runner and simulator in one session:
1. Refactor runner command handling to parse/dispatch recognized commands in textual order (single pass over extracted command blocks) rather than by category phases, preserving existing semantics for each command type (stripping consumed blocks, wait aggregation/return behavior, past-action recording, tab operations).
2. Reuse or share the same ordered block-extraction/dispatch logic with `sim_agent_service/simulator.py` where practical to prevent future drift, while keeping behavior identical for inputs currently supported by both.
3. Define and preserve deterministic behavior for multiple `wait`/`wait_until` commands in one response (e.g. last wins or documented rule) so order unification does not change wait semantics unexpectedly.
4. (Inventive, nobody asked for) Have the unified dispatcher record a compact "command sequence" trace (ordered command names/ids) in debug logs or an optional observable field for complex turns, making order-dependent simulator/human debugging easier without bloating per-turn tab interfaces.
5. Observe via `python main.py -s` with a mixed-order command string and confirm resulting state/past actions match production expectations.

## Builder notes
- Refactored `core/agent/runner.py` to process recognized commands in a single textual-order pass via `AgentRunner._handle_commands_in_order` (replacing fixed phase calls in `run`). Preserves per-command semantics (config/notes/diary/alarm/wait/app), block stripping/consumption behavior, past-action recording (including `list_diary` result), and tab operations; `wait`/`wait_until` follow last-wins semantics consistent with overwrite behavior.
- Observed: `python3 tests/sim_observe.py` completed successfully (read full transcript). Also scripted simulator dispatch with interleaved embedded commands in one text (`write_diary` -> `open_app` -> `write_diary`) showed textual-order execution/state: results interleaved as `[result,context,result,context,result,context]`, `list_directory` tab opened between diary writes, and diary content became `FIRST\nSECOND` (simulator path confirms contract; runner now uses same textual-order dispatch). No commit created in this session.
