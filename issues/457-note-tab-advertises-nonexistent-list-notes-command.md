# [P2] `__note__` tab tells the agent to recover truncated content via `list_notes` — a command neither dispatch path implements

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/notes/notes_handler.py:18-19` — `_NOTE_TAB_MAX_LINES = 12`, `_NOTE_TAB_MAX_CHARS = 1200`
  - `core/notes/notes_handler.py:256-265` — the body is cut to a bounded head preview
  - `core/notes/notes_handler.py:273-277` — the truncation marker:
    `f"... (note truncated: {total_lines} lines, {total_chars} chars total; full content via list_notes)"`
  - `core/notes/notes_handler.py:285-291` — the actual advertised `Commands:` line lists only `edit_note`, `reset_note_lifetime`, `delete_note`
  - `core/agent/runner.py:358-365` — production `recognized` command set has no `list_notes`; unrecognized blocks are skipped at `:384-386`
  - `sim_agent_service/simulator.py:359` (`_RECOGNIZED_EMBEDDED_COMMANDS`), `:742-887` (note branches), `:1117-1123` (unknown-command error) — no `list_notes` branch on the simulator path either
  - `core/agent/command_input.py:28-46` — `SHORTCUTS` table has no `list_notes` alias
  - `core/diary/diary_handler.py:54-56` — contrast: the `__diary__` marker says "full content via `list_diary`", and `list_diary` **is** handled (`runner.py:590`, `simulator.py:911`)
  - `core/notes/notes_handler.py:88` and `api_service/routers/notes_router.py:22` — `list_notes` exists only as a Python method and a REST route, never as a brace command

## Problem

The `__note__` tab is authoritative agent state, and when a note exceeds the
cap it prints a recovery instruction that does not work:

```
  ... (note truncated: 40 lines, 1949 chars total; full content via list_notes)
```

A human stepping into the agent's shoes in `python -m cli_service.server -s`
who types `{"command":"list_notes","note_id":"..."}` gets
`{"error":"Unknown command: list_notes","type":"error"}` from
`simulator.py:1118`; production silently skips the block
(`runner.py:384-386`). The `Commands:` line rendered immediately below never
mentions `list_notes` either, so the two parts of the same tab disagree.

The rest of the note body is not reachable anywhere in the agent's world:
`memory_search` returns capped snippets (`#278`/`#433`), `GET
/agents/{id}/notes` is REST-only with no tab or past-action row, and
`edit_note` overwrites rather than reads. The #113/#199 truncation therefore
silently destroys the agent's access to its own temporal memory while claiming
a recovery path that has never existed. The builder note on done #113
conflated `NotesManager.list_notes()` (an internal Python method) with an agent
brace command, which is how the false pointer was introduced.

## Why it matters (vision link)

VISION.md:22-23: "Every app human-drivable through the simulator … a human must
always be able to step into the agent's shoes." VISION.md:35-36: "anything a
human can't observe via the simulator" is a vision break. agent.md:20 says
state is tabs and the prompt is rebuilt from them — a tab that advertises a
nonexistent action makes the world lie to its own occupant. agent.md:38-42
makes simulator/runner contract parity binding (here both paths lack the
command, so the break is in core-rendered state rather than drift).

Genuinely new: #113 (done) and #199 (done) introduced/kept this exact marker
but concern per-turn bloat, not command availability; #292/#258/#326 concern
note-tab reads and caps; #261 is the same *phantom-pointer* pattern for app
handoffs, not a core system tab naming a brace command; #280/#317 concern
other advertised-but-inert command forms (`context`/`tabs`/`help`, command-less
`input`). None names `list_notes` as a missing dispatch command.

## Suggested fix

Pick one contract and make both paths agree — do not leave the marker as-is:

1. Preferred: add `list_notes` as a first-class brace command. Add it to
   `core/agent/command_input.py:SHORTCUTS`, the runner's `recognized` set
   (`runner.py:358-365`) and a branch that calls
   `notes_manager.list_notes(agent_id, …)` and returns the full body in a
   bounded, observable result; add the same branch to `simulator.py::_dispatch`
   (including its `help` catalog at `:1081-1103`) so rehearsal and production
   surface the same payload. Keep agent-ownership checks already used by the
   other note commands.
2. Alternatively (cheaper): drop the false phrase from the marker at
   `notes_handler.py:275-276` and point the agent at a command that actually
   exists, e.g. `list_diary` for the diary tier or REST `GET
   /agents/{id}/notes` for a human operator — but state clearly that the body
   is not retrievable in-tab, so the agent does not keep trying.
3. Observe (don't assert) with
   `python -m cli_service.server -s` / `tests/sim_observe.py`: create a >12-line
   note, read the rebuilt `__note__` tab, issue exactly the command the marker
   advertises on **both** paths, and read the returned context/result to
   confirm the full body is actually visible. Core change is required (tab
   rendering and both dispatch tables live in frozen `core/`), so #353's
   sanctioned-runtime-fix exception applies.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.
