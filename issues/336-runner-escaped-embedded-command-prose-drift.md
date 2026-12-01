# [P1] Runner executes escaped-quote commands embedded in prose; simulator's embedded extractor rejects them (drift)

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:473-480` — `clean = _unescape_input_quotes(raw)` then `_fix_json_keys`; on `json.loads(clean)` failure the embedded path calls `_extract_embedded_commands(raw)` with the **unescaped copy discarded**
  - `sim_agent_service/simulator.py:370-393` — `_extract_embedded_commands` parses each embedded block from the text it is given, with no quote unescaping
  - `core/agent/runner.py:331-346` — `_block_parses` guard, then `unescaped = unescape_input_quotes(response)` and `response = unescaped` when raw has no parseable block but unescaped does
  - `core/agent/runner.py:367-375` — brace scan over the now-unescaped `response`, so the embedded command is executed
  - `core/agent/command_input.py:61-79` — shared `unescape_input_quotes` used by the whole-input normalization
  - `agent.md:38-42` (testing rule 3: simulator is the contract; drift is a P0 bug), `VISION.md:32,22-23`

## Problem

For model output that embeds a command in ordinary prose with its JSON structure quotes backslash-escaped, the two paths disagree on acceptance. The simulator computes an unescaped `clean` string but throws it away when falling into embedded mode:

```python
# sim_agent_service/simulator.py:473-480
clean = _unescape_input_quotes(raw)
clean = _fix_json_keys(clean)
try:
    parsed = json.loads(clean)
    ...
except json.JSONDecodeError:
    embedded = _extract_embedded_commands(raw)   # <-- raw, not clean
```

The production runner applies the same unescape to the whole response under a guard and then executes the embedded block found in the unescaped text:

```python
# core/agent/runner.py:341-346
unescaped = unescape_input_quotes(response)
if (unescaped != response
        and not _block_parses(response)
        and _block_parses(unescaped)):
    response = unescaped
```

Verified read-only on this checkout against the repo's own helpers with
`raw = r'Please run {\"command\": \"wait\", \"duration\": 5} thanks'`:

```
SIM _extract_embedded_commands(raw)       -> []                              ("Nothing matched")
SIM _extract_embedded_commands(unescaped) -> [{'command': 'wait', 'duration': 5}]
RUN _block_parses(raw)                    -> False
RUN _block_parses(unescaped)              -> True   (response replaced -> wait executes, 5.0s)
```

So rehearsing this common model output reports "Nothing matched with the available command" (plus a user + assistant error past-action pair at `simulator.py:482-489`), while production performs the `wait`, records `{"status":"finished_waiting","duration_seconds":5.0}` and returns `wait:5.0`. The human cannot step into the agent's shoes on a wire form a model can plausibly emit.

Non-duplication: done #232 covers the **whole-input** form `{\"command\": ...}`, where the simulator accepted and the runner rejected (the inverse direction). Its fix added the runner guard and an unescape on the whole-input path, but neither it nor any open issue examines the *embedded-prose* case, where that same guard makes the runner accept while `simulator.py:480` still re-reads raw text and rejects. A grep of all Status-open issues for `embedded`/`escaped` finds no match.

## Why it matters (vision link)

`agent.md:38-42` makes the simulator the contract and calls acceptance drift a P0 bug. `VISION.md:32` names "Drift: simulator vs production `AgentRunner` accepting different things" as a first-class audit lens, and `VISION.md:22-23` requires that a human always be able to step into the agent's shoes. Here the identical text performs a real timed wait in production but nothing in rehearsal, with different history on each path.

## Suggested fix

Make the simulator's embedded path consume the same normalized text as the runner. Minimal change: at `simulator.py:480`, call `_extract_embedded_commands(clean)` (already unescaped and `fix_json_keys`-ed) instead of `_extract_embedded_commands(raw)`; confirm `_parse_json_block`'s own `fix_keys` does not double-apply harmfully. Alternatively add `unescape_input_quotes` inside `_extract_embedded_commands` under the runner's exact guard (`_block_parses(raw)` false, `_block_parses(unescaped)` true). Do **not** remove the runner guard — #232 deliberately added it to protect escaped quotes *inside* a JSON string value from `#067/#111`. Verify by observation: feed the same prose string to `python -m cli_service.server -s` and to a `_handle_commands_in_order` trace; both must produce the same `wait` outcome and the same past-action rows, and the plain and whole-input escaped forms from #232 must still match.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

