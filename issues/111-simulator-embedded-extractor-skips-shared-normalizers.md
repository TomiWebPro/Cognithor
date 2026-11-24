# [P1] Simulator's embedded-command extractor skips the shared input normalizations the runner applies

- Status: done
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
Fixed on `build/test` (2026-11-24) — simulator embedded-command parity, no core/`_lib` edits.
- `sim_agent_service/simulator.py`: `_parse_json_block` now delegates to the shared
  `parse_json_block(..., fix_keys=True)` so bare-key JSON is quoted before `json.loads`;
  `_extract_embedded_commands` now runs each parsed block through `_normalize`
  (`normalize_item`) and `normalize_command` before the recognized-set check and stores
  the normalized object; added canonical `open`/`close` to `_RECOGNIZED_EMBEDDED_COMMANDS`
  to mirror the runner set (aliases map `open_app`/`close_tab` to them). Reuses the
  existing shared helpers already imported from `core/agent/command_input.py` (import
  only, no core edits) — no new shared helper needed, so no `_lib` request.
- `tests/sim_observe.py`: added step 8d driving three embedded free-form wire forms
  (bare-key JSON, shortcut-key object, leading-slash alias) through both the simulator
  extractor and the runner scanner, reading opened labels. All three now open on both
  paths (previously "Nothing matched" in the simulator).
- Verify: `python3 tests/sim_observe.py` exited 0; `python3 -m pytest tests/test_apps_file_search.py -q`
  → 3 passed, no new failures. Commit: `fix: simulator-embedded-normalizers`.

