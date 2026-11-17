# [P1] Simulator's embedded-command extractor skips the shared input normalizations the runner applies

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `sim_agent_service/simulator.py:298-315` (`_extract_embedded_commands`), `:263-288` (`_parse_json_block`, raw `json.loads(block)` at `:284`)
  - `core/agent/runner.py:193-213` (scanner applies `normalize_item` + `normalize_command`), `:664-690` (`_parse_json_block` calls `fix_json_keys` at `:685`)
  - `core/agent/command_input.py:53-77` (shared `fix_json_keys` / `normalize_item` / `normalize_command`)

## Problem

When a command is embedded in free-form text (the production wire format), the runner's scanner normalizes every parsed block before dispatch, but the simulator's embedded extractor does neither bare-key quoting nor shortcut-key/alias normalization:

```
free text: 'thinking {"create_note": {"title":"t","content":"c"}} done'
  simulator _extract_embedded_commands -> []   (command key missing -> rejected -> "Nothing matched")
  runner scanner -> command "create_note"      -> executed

free text: 'thinking {command: "wait", duration: 5} done'
  simulator _extract_embedded_commands -> []   (bare keys fail json.loads)
  runner scanner -> command "wait"             -> executed
```

The simulator applies `_fix_json_keys`/`_normalize` only in the structured whole-input path (`simulator.py:364-365,401`), not in the embedded path. #032 added extraction of canonical `{"command":...}` blocks and #101 extracted the three normalizers into `core/agent/command_input.py`, but the embedded extractor was never wired to them — a residual of both fixes.

## Why it matters (vision link)

`agent.md:39-43` / VISION.md:32. A human pasting the exact model text that production executes gets "Nothing matched" in the simulator, breaking the human-simulation loop.

## Suggested fix

Have `_extract_embedded_commands` reuse the shared helpers before the recognized-set check: apply `fix_json_keys` inside the simulator's block parse (or share the runner's parser per #067), then `normalize_item`/`normalize_command` on `cmd_obj` before testing membership in `_RECOGNIZED_EMBEDDED_COMMANDS`. Prefer consolidating on `core/agent/command_input.py`. Add embedded-mode cases to the `tests/sim_observe.py` free-form step.

## Builder notes

