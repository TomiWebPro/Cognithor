# [P1] Simulator unescapes whole-input quotes that AgentRunner's brace parser rejects (drift)

- Status: open
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `sim_agent_service/simulator.py:436-441` (`raw.replace('\\"', '"')` before `_fix_json_keys` / `json.loads`)
  - `sim_agent_service/simulator.py:981-1002` (`wait` branch that then executes)
  - `core/agent/runner.py:326-333` (brace scan; on `ValueError` it skips the block and leaves it in `response`)
  - `core/agent/runner.py:715-719` (`_parse_json_block` delegates with `fix_keys=True`)
  - `core/agent/command_input.py:56-58` (`fix_json_keys` quotes bare keys but does **not** unescape quotes)
  - `core/agent/command_input.py:61-103` (shared scanner: `:103` raises `ValueError("Unmatched opening brace")`)
  - `agent.md:38-42` (testing rule 3: simulator is the contract; any acceptance drift is P0-class)

## Problem

`_dispatch` applies a simulator-only pre-parse rewrite that production never does:

```python
# simulator.py:436-440
clean = raw.replace('\\"', '"')          # <-- only on the simulation path
clean = _fix_json_keys(clean)
parsed = json.loads(clean)               # structured path -> command executes

# runner.py:326-333 — raw model text goes straight to the shared scanner
cmd_obj, end = self._parse_json_block(response, brace_pos)
except (ValueError, json.JSONDecodeError):
    i = brace_pos + 1
    continue                             # block silently skipped, left in response
```

Concretely, for the input `{\"command\": \"wait\", \"duration\": 5}`:

- **Simulator:** `replace` strips the escapes → `{"command": "wait", "duration": 5}` →
  `json.loads` succeeds → structured path → `wait` executes, returns a
  `finished_waiting` result, records an assistant past action, refreshes context.
- **Runner:** every `"` is backslash-escaped, so the scanner's `in_string` never
  closes, the closing `}` is consumed inside the string, and `parse_json_block`
  raises `Unmatched opening brace` (`command_input.py:103`). The block is skipped,
  `wait_seconds` stays `None`, and the raw escaped text is later recorded as a
  free-form assistant past action (`runner.py:190-195`) — a row rehearsal never writes.

This is distinct from #067/#111 (escaped quotes *inside* a JSON **string value**,
handled identically by the shared scanner) and from the done #101 (bare keys,
shortcut objects and `open`/`close` aliases, consolidated into `command_input.py`).
Here the escapes surround the **JSON structure itself** and only the simulator's
whole-input convenience layer removes them. The accepted wire form and the
resulting past-action state differ between the two paths.

## Why it matters (vision link)

`agent.md:40-42` requires `_dispatch` to accept exactly what `AgentRunner`
accepts and calls drift a P0 bug; VISION.md:32 names "Drift: simulator vs
production `AgentRunner` accepting different things", and VISION.md:22-23 requires
a human to be able to step into the agent's shoes. A human can rehearse a command
that silently does nothing in production, with a different history on each path.

## Suggested fix

Make the pre-parse quote handling one shared normalization in
`core/agent/command_input.py` and call it from **both** paths: either apply the
same `replace('\\"', '"')` in the runner before `_parse_json_block`, or drop it
from `_dispatch` so both reject. Prefer the shared-helper form so the #101
consolidation stays intact (do not reintroduce a per-path copy). Verify by
observing both plain and backslash-escaped forms of a `wait` command through
`python -m cli_service.server -s` and a `_handle_commands_in_order` trace: both
paths must produce the same `wait` outcome and the same past-action rows for each
form.

## Builder notes

