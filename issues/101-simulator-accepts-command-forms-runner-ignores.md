# [P0] Simulator accepts three command input forms that AgentRunner silently ignores (drift)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `sim_agent_service/simulator.py:291-292` (`_fix_json_keys`), applied at `:397`
  - `sim_agent_service/simulator.py:253-288` (`_SHORTCUTS`, `_normalize`), applied at `:433`
  - `sim_agent_service/simulator.py:435-436` (`command_aliases` `open_app→open`, `close_tab→close`)
  - `core/agent/runner.py:184-206` (`recognized` set; reads only `cmd_obj.get("command")`)
  - `core/agent/runner.py:657-683` (`_parse_json_block` → raw `json.loads(block)`)
  - `agent.md:39-43` (simulator is the contract; any drift is P0)

## Problem
`_dispatch` pre-normalizes input in three ways that production `AgentRunner` does not:

1. **Bare JSON keys.** `_fix_json_keys` quotes `{command: "wait", duration: 5}` before `json.loads`. Runner's `_parse_json_block` calls `json.loads(block)` on the raw text → `JSONDecodeError` → block skipped.
2. **Shortcut-key objects.** `{"open_app": {"app_id": "list_directory"}}` is rewritten by `_normalize` to `{"command": "open", ...}`. Runner reads only `cmd_obj.get("command")` (empty here), so the block is ignored.
3. **`open` / `close` aliases.** Simulator maps these to `open_app`/`close_tab` at `:435-436`; runner's `recognized` set contains only `open_app`/`close_tab`, so `{"command":"open",...}` is skipped.

Observed through both paths: each form produces a real result in the simulator but is left verbatim / inert in the runner response. This is the opposite direction from #060 (which fixed sim *rejecting* runner-accepted names), and is not the brace-parser duplication of #067 nor the rendered-affordance issue of #091 — it is three input-normalization layers present only in the simulator.

## Why it matters (vision link)
`agent.md:40-43` requires `_dispatch` to accept exactly what `AgentRunner` accepts; VISION.md:32 "Drift: simulator vs production `AgentRunner` accepting different things." A human can drive commands in the simulator that do nothing in production, breaking step-in observability (P0).

## Suggested fix
Extract one shared input-normalizer (bare-key quoting + shortcut-key objects + command aliases) used by both `_dispatch` and `_handle_commands_in_order`, or minimally port the three normalizations into the runner immediately before its `json.loads`. Coordinate with #067 (shared block parser) and #091 (affordance rendering) so the shared fix does not conflict. Verify by running all three probe inputs through both paths and confirming identical executed results.

## Builder notes
- Fix dept run (build/fix), synced with `git merge main` first (clean fast-forward, no conflicts). Did NOT work the three older open P0s: #088 (net-owned `apps/fetch_url/handler.py`), #095 (fs-owned `apps/sqlite_query/handler.py`) and #099 (dev-owned `apps/python_sandbox/handler.py`) — their suggested fixes live entirely in dept-owned app dirs, forbidden by the hard single-writer rule (COORDINATION.md hard rules 4/23, VISION extension-only). #101 is the oldest open P0 whose fix is outside any dept-owned app dir; core change is unavoidable because the drift is in `sim_agent_service/simulator.py` + `core/agent/runner.py`.
- Extracted the simulator's three input-normalization layers into a single shared module `core/agent/command_input.py` so the accepted-input set cannot drift again (issue's primary suggestion): `fix_json_keys` (bare-key `{command: "wait"}` quoting), `normalize_item` (shortcut-key objects like `{"open_app": {...}}` -> `{"command": "open", ...}`), and `normalize_command` (`open_app`->`open`, `close_tab`->`close` aliases).
- `sim_agent_service/simulator.py` now imports these (local `_SHORTCUTS`/`_normalize`/`_fix_json_keys` copies and the inline `command_aliases` map removed; dropped the now-unused `re` import). Behavior is byte-for-byte identical — call sites `_fix_json_keys`/`_normalize` kept as import aliases.
- `core/agent/runner.py` `_handle_commands_in_order` now applies `normalize_item` + `normalize_command` right after `_parse_json_block`, and `_parse_json_block` applies `fix_json_keys` before `json.loads`. Added `open`/`close` to the recognized set and routed them to `_do_open_app`/`_do_close_tab`. Bare-key JSON, shortcut-key objects and the `open`/`close` aliases are now executed in production exactly as in the simulator (agent.md rule 3).
- Added an issue-#101 protocol-loop step to `tests/sim_observe.py` that builds an `AgentRunner` from the same services and drives all three previously-simulator-only forms through BOTH `_dispatch` and `_handle_commands_in_order`, reading the effect (an opened labeled tab) on each path.
- Verified: `python3 tests/sim_observe.py` exit 0, full session healthy, `OBSERVE SESSION COMPLETE`. Observed `### #101 form 'bare-key JSON': simulator_opened=True runner_opened=True`, `### #101 form 'shortcut-key object': simulator_opened=True runner_opened=True`, `### #101 form 'open alias': simulator_opened=True runner_opened=True`. `pytest -q`: 2 passed, 1 pre-existing failure in `test_apps_file_search.py` (stale `alpha.py` interface-wording assertion) reproduced identically on a clean HEAD worktree — unrelated to this fix.
- Commit: `fix: #101 share command-input normalizer so runner accepts simulator-only forms`.
