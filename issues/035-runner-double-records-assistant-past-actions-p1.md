# [P1] `AgentRunner` double-records assistant past actions, bloating rebuilt context

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/agent/runner.py:138-145` (`run` always records the final stripped LLM response as an assistant past action and trims)
  - `core/agent/runner.py:469-505` (`_do_execute` records full app execution results per execute, with summary/app_id)
  - `core/agent/runner.py:507-525` (`_do_open_app` records open results)
  - `core/agent/runner.py:302-320` (`list_diary` records its result payload)
  - `core/past_action/past_actions.py` / past-actions tab rendering (history included in every rebuilt context)
  - `sim_agent_service/simulator.py` dispatch records per-command outcomes (different granularity)

## Problem
Production `AgentRunner.run()` appends a final assistant past-action entry containing the entire post-processed response string after command handling:

```python
# core/agent/runner.py:138-145
response = self._handle_app_commands(response, agent_id)
...
if self.past_actions_svc is not None:
    self.past_actions_svc.record_action(agent_id, "assistant", response)
    self.past_actions_svc.trim_actions(agent_id, agent.max_past_actions or 15)
```

But command handlers already record structured outcomes during the same turn, e.g. per-app execute results in `_do_execute` (`runner.py:499-505`, including full result JSON and summary), open results in `_do_open_app` (`runner.py:519-524`), and `list_diary` results in `_handle_notes_diary_commands` (`runner.py:317-319`). This produces duplicate/overlapping assistant records for one model turn (granular records plus the aggregate stripped response), consuming `max_past_actions` budget faster and increasing tokens paid on every subsequent context rebuild.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Past actions are part of rebuilt state; duplicated per-turn records waste slots and tokens, reducing useful history density and harming lean/fast behavior.

## Suggested fix
Make past-action recording single-source and non-duplicative for a turn:
1. Decide one canonical recording strategy for runner turns (e.g. keep per-command structured records and only record a final assistant entry when there is meaningful non-command response text remaining, or record once with a compact summary) and implement it in `runner.py` so executes/opens/list_diary are not double-counted.
2. Ensure `past_action_summary` (when provided) is preferred for compactness where appropriate, while keeping enough detail for observability/debugging.
3. Align semantics with simulator expectations where reasonable so observed past-actions behavior matches production without redundant entries.
4. Observe via simulator/scripted run that a turn with app commands no longer creates avoidable duplicate assistant past-action rows and that `max_past_actions` reflects distinct actions.

## Builder notes
Fixed in `core/agent/runner.py` `AgentRunner.run()`: the final assistant
past action is now recorded only when meaningful non-command text remains
after `_handle_commands_in_order` (guard `if response and response.strip()`);
`trim_actions` still always runs. Previously a pure-command turn recorded an
empty duplicate `summary="response"` row on top of the structured command
action, consuming `max_past_actions` budget on every rebuilt context.

Core change is unavoidable: the duplicate originates in the production
runner's per-turn recording path, not in any app, so no app-shaped fix exists;
dept-owned app dirs are out of scope for this fix loop anyway.

Verification (observe, don't assert):
- `python3 tests/sim_observe.py` exit 0, 572 lines, "OBSERVE SESSION COMPLETE";
  #101/#107/#033 protocol-loop prints unchanged from baseline.
- Focused `AgentRunner.run()` observation: pure-command `{close_tab}` turn
  records only the structured `close_tab` action (no empty `response` row); a
  text-only turn still records its `response`; a command+text turn records both
  the structured action and the leftover text.

Commit: `fix: #035 skip empty assistant past actions after command handling`
