# [P0] Simulator accepts three command input forms that AgentRunner silently ignores (drift)

- Status: open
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
