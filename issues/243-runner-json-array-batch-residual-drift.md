# [P1] JSON-array batch input leaves "[,]" residue in production past actions and response

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `sim_agent_service/simulator.py:436-441` (whole-array parse), `:459-476` (per-item dispatch)
  - `core/agent/runner.py:325-333` (brace scan), `:685-694` (head/residual rewrite), `:697-704` (`residual` / `result_only`), `:190-195` (free-form past-action record)
  - `tests/test_core_parity_batch_array.py:69` (drives the runner with `''.join(...)`, never a real array literal)

## Problem

The simulator consumes a JSON array as one submission and dispatches every
element, leaving no wrapper text behind:

```python
# sim_agent_service/simulator.py:440-441
parsed = json.loads(clean)
items = parsed if isinstance(parsed, list) else [parsed]
...
for item in items:                      # :459
    ...
```

Production `AgentRunner._handle_commands_in_order` instead scans for `{` one
block at a time and splices each consumed block out of the response:

```python
# core/agent/runner.py:687-694
head = response[:brace_pos].rstrip()
if injected:
    replacement = head + ("\n" if head else "") + injected
else:
    replacement = head
response = (replacement + response[end:]).strip()
```

For `[{"command":"wait","duration":1},{"command":"wait","duration":2}]` both
commands execute, but the array punctuation is retained by each splice: after
the first block the response is `[,{"command": ...}]`, after the second it is
`[,]`. Then `residual = response` (`:700`) and, because `wait` injects no result
markers, `result_only = bool(injected_markers) and not residual.strip()`
(`:703`) is False. `run()` therefore writes a literal assistant past-action row
whose content is `[,]` (`:190-195`) and returns `"response": "[,]"` to the API
caller. The residue also survives injected-result commands
(`write_diary` / `list_diary`) after the markers are stripped at `:701-702`.

A real JSON array is an advertised wire form — the simulator's help lists
`"batch": '[{...}, {...}]'` (`simulator.py:1064`) and `core/app/list_apps.py`
emits batch hints — so a human rehearsing a batch sees clean results while the
production agent carries a junk `[,]` line in its rebuilt `__past_actions__` tab
on every subsequent turn. `tests/test_core_parity_batch_array.py:69` only ever
drives the runner with concatenated objects (`''.join(...)`), so the actual
array form is untested on the production path. No existing issue names array
delimiters: #032 is about free-form input parsing, #195 about *rejected*
command blocks, and #239 about unrecognized commands.

## Why it matters (vision link)

agent.md:38-42 Testing rule 3: "The simulator is the contract — `_dispatch`
must always accept exactly what production `AgentRunner` accepts ... treat that
as a P0 bug." VISION.md:32 names "Drift: simulator vs production AgentRunner
accepting different things" as a first-class audit lens. Because context is
rebuilt every turn (VISION.md:24-25), the spurious row is re-paid on every turn,
and VISION.md:22-23 requires that a human be able to step into the agent's
shoes — here the two worlds visibly diverge.

## Suggested fix

A core edit is unavoidable: the divergence is in the runner's own response
rewrite, while the simulator side is already correct.

1. In `core/agent/runner.py`, detect an array request before the brace scan
   (`response.strip()` starts with `[` and `json.loads` yields a list) and
   dispatch each element through the same recognized-command path used for a
   single object, treating the whole array as consumed.
2. Do not splice `[`/`,`/`]` back into the residual. For array input set the
   leftover response to `''` so `result_only` behaves as it does for a pure
   command turn and no `[,]` free-form past-action row is written.
3. Extend `tests/test_core_parity_batch_array.py` with one case that drives
   **both** paths with a real array literal and asserts no `[,]` appears in the
   saved past actions or the returned `response` field.
4. Per agent.md testing rules, observe in `python -m cli_service.server -s`
   that both a single command and a batch still produce identical, clean
   context; do not add wording snapshots.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

