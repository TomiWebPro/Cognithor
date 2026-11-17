# [P1] Runner `create_note`/`edit_note` parsing drops optional params accepted by simulator

- Status: done
- Area: drift
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/agent/runner.py:210-244` (`_handle_notes_diary_commands` create/edit branches)
  - `sim_agent_service/simulator.py:525-573` (`_dispatch` create_note/edit_note handling)
  - `core/notes/notes_manager.py` (supports configurable interaction lifetime on create and title updates via manager API; invoked differently by runner vs sim)

## Problem
Production `AgentRunner` and the simulator accept the same note command names but honor different parameter sets, so equivalent commands behave differently.

**`create_note`**: runner extracts only `title` and `content` and always creates with manager defaults:

```python
# core/agent/runner.py:210-225
create_pattern = _re.compile(
    r'\{"command"\s*:\s*"create_note"\s*,\s*"title"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
)
...
title = match.group(1)
content = match.group(2)
note_id = notes_mgr.create_note(agent_id, title=title, content=content)
```

Simulator also accepts `max_interactions` and forwards it:

```python
# sim_agent_service/simulator.py:525-533
title = item.get("title", "")
content = item.get("content", "")
max_int = item.get("max_interactions", 10)
note_id = notes_manager.create_note(agent_id, title=title, content=content, max_interactions=max_int)
```

**`edit_note`**: runner extracts only `note_id` and `content` and cannot update title:

```python
# core/agent/runner.py:230-241
write_pattern = _re.compile(
    r'\{"command"\s*:\s*"edit_note"\s*,\s*"note_id"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"content"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}'
)
...
note_id = match.group(1)
content = match.group(2)
notes_mgr.update_note(note_id, content=content)
```

Simulator accepts optional `title` and passes it through (`sim_agent_service/simulator.py:548-565`).

As a result, a human/agent can set initial note lifetime or retitle a note in the simulator, but the same intent issued as a production agent command is partially ignored (lifetime forced to default, title unchanged).

## Why it matters (vision link)
`agent.md` (Testing rules): "The simulator is the contract. `sim_agent_service/simulator.py` `_dispatch` must always accept exactly what production `AgentRunner` accepts..." and "a human must always be able to step into the agent's shoes." Parameter/behavior drift in core memory commands makes simulator observations non-representative of production and can silently drop useful agent intent.

## Suggested fix
Align runner note-command handling with simulator semantics while keeping parsing robust: for `create_note`, accept and forward optional `max_interactions` (validated/defaulted consistently with simulator/notes manager); for `edit_note`, accept optional `title` and pass it to `update_note` when present (and preserve current content-only edits). Prefer parsing these commands via JSON block extraction (as done for `list_diary` in `runner.py:294-319` / app commands) rather than rigid field-order regexes so key order and harmless extra fields do not break parity. Verify by observing in simulator that creating a note with custom `max_interactions` and editing a note's `title` produces the same state/effects the production runner path would apply for equivalent commands.

## Builder notes
Fixed in `core/agent/runner.py`. Both note-command dispatch paths now match simulator semantics: `create_note` reads optional `max_interactions` (default 10, invalid values fall back to 10) and forwards it to `NotesManager.create_note`; `edit_note` reads optional `title` and passes it to `NotesManager.update_note` (content-only edits still work). Applied to the live `_handle_commands_in_order` path and the legacy `_handle_notes_diary_commands` path for consistency. Parsing was already via shared JSON-block extraction (`_parse_json_block` + `normalize_item`), so the "prefer JSON over regex" suggestion was already satisfied. Core change is unavoidable here: the drift is in the production runner command parser itself, not in any app — there is no app-shaped fix.

Verified by observation (no assertions): `python3 tests/sim_observe.py` exit 0 (notes create -> memory_search -> READ context flow clean). Focused runner-path observation (`create_note` with `max_interactions=25`, `edit_note` with `title`, invalid-int fallback) showed runner state `max_interactions=25`, retitled title, and invalid -> 10 — matching the simulator (`dispatch`) results exactly.

Commit: `fix: #029 align runner note-command params with simulator`
