# [P0] Simulator's advertised command-less `input` form is inert in production `AgentRunner` (drift)

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:496-505` — `if not command:` routes a command-less object to `_handle_input()`, appends its result and records an assistant past action
  - `sim_agent_service/simulator.py:281-327` — `_handle_input()` returns `{"status":"received","input":...,"context":...,"combined_payload":...}`
  - `sim_agent_service/simulator.py:1070` — help catalog advertises `{"input": "..."} or plain text` as a first-class command
  - `core/agent/command_input.py:29-48` — `SHORTCUTS` has no `input` key, so `normalize_item` leaves the object untouched
  - `core/agent/runner.py:339-344` — `command = ...get("command","")` is `""`, not in `recognized`, so `i = end; continue` and the block is left in `response`
  - `core/agent/runner.py:685-695,190-195` — unconsumed block survives as residual `response` and `run()` records it verbatim as a free-form assistant past action (or nothing on a pure-command response)

## Problem

The simulator treats a JSON object with no `command` field as an "this is what
the agent hears" input command. This is an advertised, first-class form, not a
malformed edge case:

```python
# sim_agent_service/simulator.py:488,496-505
command = normalize_command(str(item.get("command", "")).lower())
...
if not command:
    handler_result = _handle_input(json.dumps(item), services, agent_id, agent=agent)
    results.append(handler_result)                 # structured observed result
    ...  # + assistant past action {"status":"received","input":...}
    continue
```

`{"input": "hello"}` therefore produces a `status: received` result plus a
fresh rebuilt context in rehearsal. Production cannot reach that path:

```python
# core/agent/runner.py:339-344
if isinstance(cmd_obj, dict):
    cmd_obj = normalize_item(cmd_obj)              # "input" is not a SHORTCUTS key
command = normalize_command(str(cmd_obj.get("command", "")).lower())  # ""
if command not in recognized:
    i = end
    continue                                       # block stays in `response`
```

The raw `{"input":"hello"}` text is then left in the turn response and recorded
verbatim by `run()` (`runner.py:190-195`) as an assistant past action — no
`status`, no result payload, no context observation. A human rehearsing the
documented `input` form learns a faithful interaction; the identical production
input silently corrupts rolling history instead.

## Why it matters (vision link)

`agent.md:38-42` (Testing rule 3) is binding: `sim_agent_service/simulator.py`
`_dispatch` must accept exactly what `AgentRunner` accepts, and drift is
explicitly called "a P0 bug." `VISION.md:32` names "Drift: simulator vs
production `AgentRunner` accepting different things" directly; `VISION.md:22-23`
requires a human to be able to step into the agent's shoes via the simulator.

This is not already filed. Done #101 shared the three normalizations and added
only `open`/`close` to `recognized`; open #280 is scoped to the six
`SHORTCUTS` observation/REPL keys (`list_apps`, `list_tabs`, `context`, `help`,
`quit`, `exit`) — `input` is absent from that table and is handled by a wholly
different `if not command:` branch, not a shortcut key. Open #096 and
`207-simulator-plain-input-double-alarm-collection` both *assume* `_handle_input`
exists and analyze its internals (visibility flags; double alarm collection);
neither names the runner-side acceptance asymmetry. `tests/test_core_command_set_parity.py`
does not exercise this form.

## Suggested fix

Core/sim-local, one session — the drift lives in `core/agent/runner.py` and
`sim_agent_service/simulator.py`, so a core edit is unavoidable (same reasoning
as #101/#280). Pick one contract and apply it to both paths:

1. **Preferred (behave identically):** add an `input` branch to
   `AgentRunner._handle_commands_in_order` that consumes command-less objects via
   the same `_handle_input`-equivalent builder and emits the same compact
   result/past-action shape. Share the result builder in
   `core/agent/command_input.py` so the two paths cannot re-diverge.
2. **Alternative (inert everywhere):** if plain-input is simulator-REPL-only,
   remove the `if not command:` branch (`simulator.py:496-505`), the `_handle_input`
   helper and the `input` help-catalog entry (`simulator.py:1070`) so both paths
   treat the object as unrecognized.
3. Verify by observation, not assertions: drive `{"input":"hello"}` through
   `_dispatch` and `AgentRunner.run()` on the same agent; the in-turn result and
   rebuilt `__past_actions__` text must match. Run `tests/sim_observe.py` and read
   the full output.

## Builder notes

Took the preferred contract: behave identically. `AgentRunner.
_handle_commands_in_order` now observes a JSON object with no ``command``
through the same builders the simulator uses
(`input_command_payload` / `input_past_action` / `hidden_context_tabs` in
`core/agent/command_input.py`), surfaces it in `visible_results` as
`{"command": "input", "data": {...status, input, context, combined_payload,
hidden_tabs}}` and persists only the compact `status/input/hidden_tabs` row.
The simulator's `_handle_input` and its past-action projection now call the
same helpers, so the shapes cannot drift.

Also hardened the consumed-block splice: it resumes scanning at
`len(replacement)` instead of `brace_pos`, so an injected result JSON block
(e.g. the diary marker) can never be re-read as a command-less `input` command
on the next scan.

Evidence: `{"input": "hello world"}`, `{"input": 5}` and
`{"input": {"nested": true}}` produce the same `status: received` observation,
the same `input` value and the same assistant-row key set on both paths, with
no verbatim `{"input": ...}` row; a diary turn still records exactly one
`__diary__` row and no spurious input row. The old
`test_core_input_command_form_inert_runner_baseline.py` now asserts the fixed
result.

Regression test: `tests/test_core_input_command_form_parity_fix.py`
(3 parametrized forms + marker-rescan guard; `pytest -q` 9 passed with the
updated baseline and #250's test).
Commit: `fix: 317 observe command-less input form in the runner` (this commit;
`git log --grep 'fix: 317'`).
