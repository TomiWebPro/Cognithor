# [P0] Embedded-command turns with surrounding prose persist a runner-only assistant past-action row; the simulator discards the prose

- Status: done
- Area: drift
- Found: 2026-11-28 by cognithor-audit (run #issue-finder-2026-11-28)
- App/core paths:
  - `sim_agent_service/simulator.py:479-494` — on whole-input parse failure the embedded path dispatches only the extracted command dicts; the raw text is recorded as one `user` row at `:494` and no free-form assistant row is ever written
  - `sim_agent_service/simulator.py:370-393` — `_extract_embedded_commands()` appends only recognized command objects (`:390-391`); surrounding prose is never emitted as a result or past action
  - `core/agent/runner.py:785-794` — the consumed-block splice keeps the head/tail prose (`head = response[:brace_pos]`, `response = (replacement + response[end:]).strip()`)
  - `core/agent/runner.py:800-804` — `result_only` is False for any command that injects no result marker (wait/execute/open/close/note/alarm/…), so the retained prose is "meaningful non-command text"
  - `core/agent/runner.py:206-211` — `run()` records that retained prose verbatim as an extra `assistant` past action with `summary="response"`
  - `core/agent/runner.py:269` — the same retained prose is returned to the API caller as `result["response"]`
  - `agent.md:38-42` (testing rule 3: simulator is the contract; drift is a P0 bug), `VISION.md:22-23,32`

## Problem

For the ordinary model output shape "prose + embedded command + prose", the two paths write different `__past_actions__` world state and return different in-turn text. The simulator throws the prose away; production persists it as a new assistant row that is re-paid into every later rebuilt context.

```python
# sim_agent_service/simulator.py:479-494
except json.JSONDecodeError:
    embedded = _extract_embedded_commands(raw)   # only command dicts come back
    ...
    items = embedded
    embedded_mode = True
    if past_actions_svc:
        past_actions_svc.record_action(agent_id, "user", raw, ...)   # no assistant prose row
```

```python
# core/agent/runner.py:785-804  (brace splice keeps head/tail prose)
head = response[:brace_pos].rstrip()
response = (replacement + response[end:]).strip()
...
result_only = bool(injected_markers) and not residual.strip()   # False for `wait`

# core/agent/runner.py:206-211
if response and response.strip() and not result_only:
    self.past_actions_svc.record_action(agent_id, "assistant", response, summary="response", ...)
```

Traced on current `main` with the two dispatch entry points and the same input
`Before {"command":"wait","duration":1} After` (no `injected_markers`, so
`result_only=False`):

```
SIM results:       [wait outcome, context];  past actions = [user: <whole raw string>, assistant: wait outcome]
RUN response field: "Before After"
RUN past actions:  [assistant: wait outcome, assistant(summary="response"): "Before After"]
```

The words `Before`/`After` never appear in a simulator assistant row or in any
simulator result, but in production they become a persisted `HARNESS:` row and
the API `response`. This is not a wording-only difference: it changes the row
set and the effective history length of `__past_actions__`, the authoritative
world the agent sees on every turn.

Non-duplication (all of these are separate, narrower threads):
- #250 targets only the internal `[write_diary result]` / `[list_diary result]` **marker** on mixed-prose diary turns. Its suggested fix strips the marker from the returned response; that still leaves the prose-only assistant row and still leaves the simulator without it. This finding covers every non-diary embedded command too (wait/execute/open/close/note/alarm…), where no marker is injected at all.
- #243 is JSON-array `[,]` wrapper residue; #439 is a non-object array element.
- #336 is acceptance drift for backslash-escaped quotes embedded in prose; it does not touch how the surviving prose is recorded.
- #277 is about simulator `user`-role rows vs production `assistant` rows for the command itself; this is an additional production-only `assistant` prose row and a missing `response` field on the simulator side.

## Why it matters (vision link)

`agent.md:38-42` (binding): "`_dispatch` must always accept exactly what production `AgentRunner` accepts … treat that as a P0 bug." `VISION.md:32` names simulator/production drift as a first-class audit lens; `VISION.md:22-23` requires a human to step into the agent's shoes with a truthful view, and `VISION.md:24-25` makes every spurious `__past_actions__` row a cost paid on every subsequent turn. `agent.md:20-24` establishes tabs — not transcript — as the authoritative state.

## Suggested fix

Core-local, unavoidable: both the splice that retains the prose and the recording of it live in `AgentRunner`, which is the frozen dispatch contract.

1. Pick the contract and make both paths match. Preferred (app-shaped, no simulator feature added): in `core/agent/runner.py:785-804`, once a brace block is consumed, drop the prose head/tail from `response` exactly as the simulator's `_extract_embedded_commands` does, so `result_only` is True for a pure embedded-command turn and `run()` writes no free-form `response` row. Keep the structured per-command past actions and in-turn `command_results` byte-for-byte unchanged.
2. If the prose is instead considered part of the agent's world (so production must keep it), add the identical assistant prose row + `response` field to the simulator's embedded branch at `simulator.py:491-560`. Do not do both.
3. Do not regress #250 (marker stripping), #243/#439 (array residue), #336 (escaped embedded commands), or #063 (pure-result turns must not gain an empty row).
4. Verify by observation, not assertion (agent.md rule 1): drive the same `Before {"command":"wait","duration":1} After` text through `python -m cli_service.server -s` and through a full `AgentRunner.run()` turn with an LLM stub, then read both rebuilt `__past_actions__` tabs and the API-returned `response`. The row shapes and returned text must match; no wording snapshots.

## Builder notes

Took the preferred contract (option 1, no simulator feature added). In
`AgentRunner._handle_commands_in_order` a new `consumed_any` flag is set by the
existing `if consumed:` splice; the returned response is then `""` whenever any
command block was consumed, so the surrounding prose is discarded exactly as
the simulator's `_extract_embedded_commands` branch does. Structured per-command
past actions and the in-turn `command_results` are untouched. This also makes
`result_only` True for marker turns, so `run()` writes no free-form
`summary="response"` row and the API `response` no longer carries prose.

Side effects observed and re-pinned in the baselines that previously asserted
the buggy residual: `test_core_parity_embedded_shortcut_smoke.py` (prose no
longer survives), `test_core_parity_input_edges.py` (mixed diary turn is now
result-only), `test_core_json_array_batch_residue_drift_baseline.py` and
`test_core_json_array_nonobject_element_drift_baseline.py` (array wrappers are
dropped with the consumed command). #250's marker tests were updated for the
result-only outcome; no marker or wording assertions were weakened.

Evidence: the full `AgentRunner.run()` turn
`Before-the-command {"command":"wait","duration":1} After-the-command` returns
`response == ""` and `__past_actions__` holds exactly the same single
`finished_waiting` row (same key set) as the simulator, with neither prose token
present anywhere. A prose + `create_note` turn records no assistant row on the
runner path, matching the simulator.

Regression test: `tests/test_core_embedded_prose_past_action_parity_fix.py`
(wait-prose full turn + note-prose no-row; `pytest -q` 28 passed together with
all updated baselines).
Commit: `fix: 509 discard embedded-command prose in runner response` (this
commit; `git log --grep 'fix: 509'`).
