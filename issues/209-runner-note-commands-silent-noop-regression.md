# [P0] Note edit/reset/delete silently consume invalid `note_id`s in the runner while the simulator shows errors (reverted #147 fix)

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24)
- App/core paths:
  - `core/agent/runner.py:409-426` (`edit_note`), `:430-449` (`reset_note_lifetime`), `:453-480` (`delete_note`) — each checks `get_note(...) is not None` but then unconditionally sets `consumed = True` with no error result
  - `core/agent/runner.py:276` (`_drop_command_block`) and `:685` (`if consumed:`) — the JSON command block is stripped from the response the agent/human sees
  - `sim_agent_service/simulator.py:734-741`, `:778-784`, `:805-811` — same three commands emit `{"error":"note_id required for <cmd>"}` / `{"error":"Note '<id>' not found"}` via explicit validation
  - `issues/147-runner-note-commands-skip-existence-validation-p2.md` — Status `done`; its builder notes and fix commit `4dd8075` added the runner-side errors
  - Commit `4da103a` ("unblock gate - revert core edits, sim-side note parity") removed those runner checks again while leaving the simulator's validation in place

## Problem

The #147 fix is not present on current `main`. The runner's three note branches are back to presence-only guards: an empty or unknown/foreign `note_id` passes the outer check, fails the owner-scoped `get_note` lookup, and is then silently consumed:

```python
# core/agent/runner.py:409-426 (edit_note; reset/delete at 430-449, 453-480 are the same shape)
note_id = cmd_obj.get("note_id")
content = cmd_obj.get("content")
if note_id is not None and content is not None:
    note_id = str(note_id)
    if self.notes_manager.get_note(note_id, agent_id) is not None:
        ... update_note ...
        visible_results.append({"command": "edit_note", "data": note_result("updated", note_id)})
    consumed = True                       # <-- no else, no _record_command_outcome
else:
    response, i = self._drop_command_block(response, brace_pos, end)
```

`git show 4da103a -- core/agent/runner.py` confirms the three `_record_command_outcome(..., {"error": ...})` calls were deleted and the `if ... is None` checks inverted back to `is not None`. The simulator half was not reverted — it still validates and emits errors at `simulator.py:734-741`, `:778-784`, `:805-811`.

Concrete repro, identical JSON through both paths:

```
{"command":"edit_note","note_id":"nonexistent","content":"hi"}
{"command":"delete_note","note_id":""}
```

- Simulator: `{"type":"error","data":{"error":"Note 'nonexistent' not found"}}` (or `"note_id required for delete_note"`), immediately visible to the human.
- Runner: the block is dropped, no `visible_results` entry, no past action, no error — and because `injected_markers` stays empty, `run()`'s final assistant row (`runner.py:188`) is skipped too. The production agent believes the edit happened and the human reviewing production sees nothing.

This follows the same "done fix reverted on main" pattern as #199 (which re-filed reverted note/past-actions caps). #147 is done, not open, so no open issue covers the current state. It is also distinct from #192 (non-string `note_id` crash — that coercion is present at `simulator.py:722-723,759-760,800-801`), #118/#137 (coercion), #127 (missing content wipe), #138 (tab-close scope), #144 (owner scoping), #029 (optional params) and #052 (past-action recording).

## Why it matters (vision link)

agent.md Testing rule #3 (lines 38-42) is binding: "The simulator is the contract. `_dispatch` must always accept exactly what production `AgentRunner` accepts … Any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." VISION.md:32 names simulator-vs-runner divergence as a first-class audit lens; VISION.md:22-23 requires the human rehearsing to see what the agent will actually do. Here a hallucinated or foreign note id looks like a silent success in production and an explicit error in rehearsal, hiding state errors from both the agent and the observer.

## Suggested fix

Re-apply #147 in one session, keeping both paths identical:

1. In each of the three runner branches, reject a falsy `note_id` and check `get_note(note_id, agent_id)` before mutating; on failure call `_record_command_outcome(agent_id, {"error": "note_id required for <cmd>"})` or `{"error": "Note '<id>' not found"}` and leave the JSON block unconsumed. Keep success paths, `visible_results` shapes and the owner scoping unchanged.
2. Note this is a frozen-core edit (both endpoints are the contract), so state the VISION.md:13 / COORDINATION.md rule 2 exception in the builder notes. Do not "fix" it by deleting the simulator's validations — that would make both paths silently mislead the human.
3. Observe (don't assert) via `python -m cli_service.server -s` and a production-run trace: the three commands with ids `"nonexistent"`, `""` and a foreign-agent id show the same error payload in both paths; a real note still edits/extends/deletes and refreshes its tab; `tests/sim_observe.py` still exits 0.

## Builder notes

Re-applied the reverted #147 fix on current `build/test` (run 2026-11-25).
Edited `core/agent/runner.py` only (no `sim_agent_service/` change was needed —
the simulator's validation half was never reverted). In `edit_note`,
`reset_note_lifetime` and `delete_note` the runner now coerce `note_id` exactly
as the simulator does, reject a falsy id and an owner-scoped missing note with
the simulator's identical error payload (`note_id required for <cmd>` /
`Note '<id>' not found`) surfaced via `visible_results`, and consume the block
on every branch. Missing `content` / missing-or-invalid `max_interactions`
remain the shared no-op branches (issues #127 / #112). No note past actions are
recorded on either path, preserving the #052/#180 parity asserted by
`tests/test_core_command_set_parity.py`.

Frozen-core exception: `VISION.md:13` / `COORDINATION.md` rule 2 normally bar
builder edits to `core/`, but agent.md Testing rule #3 makes the
simulator-vs-runner contract binding and this issue is the explicit
P0 drift fix for the reverted #147 work; the matching open issue (#209) is
flipped to `done` in this same run/commit.

Verification (observed, not asserted): `python3 tests/sim_observe.py` exits 0;
`python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
= 22 passed (baseline 22 passed, no new failures). Direct observation of the
five malformed-id cases showed byte-identical sim/run error payloads with the
command block consumed. Commit: `fix: 209 re-apply reverted 147 note validation`.

