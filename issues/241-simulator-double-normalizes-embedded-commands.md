# [P1] Simulator normalizes embedded free-form commands twice; multi-shortcut objects dispatch a different command than production

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths: sim_agent_service/simulator.py:366-375,473; core/agent/runner.py:339-341; core/agent/command_input.py:106-120

## Problem

The simulator calls `normalize_item` **twice** on the same embedded free-form command
object: once in `_extract_embedded_commands` and again in `_dispatch`. Production
`AgentRunner` calls it exactly once.

```python
# sim_agent_service/simulator.py:372 (_extract_embedded_commands) -- pass 1
cmd_obj = _normalize(cmd_obj)
command = normalize_command(str(cmd_obj.get("command", "")).lower())
if command in _RECOGNIZED_EMBEDDED_COMMANDS:
    commands.append(cmd_obj)
...
# sim_agent_service/simulator.py:473 (_dispatch) -- pass 2 on the same object
item = _normalize(item)
command = str(item.get("command", "")).lower()
command = normalize_command(command)

# core/agent/runner.py:339-341 -- one pass
if isinstance(cmd_obj, dict):
    cmd_obj = normalize_item(cmd_obj)
command = normalize_command(str(cmd_obj.get("command", "")).lower())
```

`normalize_item` is first-match-wins and therefore **not idempotent** for objects with
more than one shortcut key (`core/agent/command_input.py:106-120`): it returns on the
first matching `SHORTCUTS` key and folds every other key into the result.

```python
for key, (cmd, prop) in SHORTCUTS.items():
    if key in item:
        normalized = {"command": cmd}
        ...
        for k, v in item.items():
            if k != key:
                normalized[k] = v
        return normalized        # first matching shortcut wins
```

Concrete divergence for embedded text containing two shortcuts, e.g.
`thinking... {"open_app": {"app_id": "list_directory"}, "wait": {"duration": 1}} ...`:

- Simulator pass 1 (`open_app` wins) -> `{"command":"open","app_id":...,"wait":{...}}` ->
  recognized. Pass 2 sees `open_app` gone but `wait` still present -> rewrites to
  `{"command":"wait","duration":1}` -> **executes `wait`; no tab opens**.
- Runner pass 1 -> `{"command":"open","app_id":...,"wait":{...}}` -> **executes `open`;
  a tab opens**, no wait.

Whole-input structured commands are normalized once on both paths, so this is specific
to the embedded free-form path — exactly the path built for VISION.md:5's "any model —
including small local ones with no tool-use API."

## Why it matters (vision link)

agent.md:38-42 (Testing rule 3) is binding: "`sim_agent_service/simulator.py` `_dispatch`
must always accept exactly what production `AgentRunner` accepts ... Any drift breaks a
human's ability to step into the agent's shoes — treat that as a P0 bug." Also violates
VISION.md:32 (drift is a first-class audit lens) and VISION.md:5-6 (any model must drive
the harness identically). A human rehearsing in the simulator sees a different tool
execute than production for the identical model output.

## Suggested fix

Remove the redundant normalization on embedded items in the simulator's `_dispatch`
(they were already normalized by `_extract_embedded_commands` at :372), keeping a single
pass on both paths and preserving the #111 fix's intent. Alternatively make
`normalize_item` idempotent (detect an already-canonical `command` before applying a
shortcut). Add a simulator/runner parity smoke case with two shortcut keys in one
embedded block; observe via `tests/sim_observe.py` that both open a tab.

## Builder notes
Fixed on `build/test` (sim-only). In `sim_agent_service/simulator.py::_dispatch`
the redundant `_normalize(item)` is now skipped when `embedded_mode` is true —
those items were already normalized once by `_extract_embedded_commands`,
mirroring the runner's single pass. `normalize_item` is first-match-wins and
not idempotent, so the old second pass could rewrite a trailing `wait`
shortcut and execute `wait` instead of `open`. Structured whole-input items
are still normalized exactly once in `_dispatch`.

Added `test_embedded_multi_shortcut_object_dispatches_identically` to
`tests/test_core_command_set_parity.py`: the same embedded text with both
`open_app` and `wait` shortcuts yields `open` on both paths and opens one
`list_directory` tab in each. Direct observation confirmed identical command
and tab state (`simulator result commands: ['open']`, `runner visible
commands: ['open']`, both one tab, `wait_seconds=None`).
Verification: `python3 tests/sim_observe.py` exit 0;
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
= 22 passed, no new failures.
Commit: `fix: #241 normalize embedded simulator commands only once`.

