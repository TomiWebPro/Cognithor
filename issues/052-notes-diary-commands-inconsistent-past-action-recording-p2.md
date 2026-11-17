# [P2] Notes/diary commands have inconsistent past-action recording (observability gap)

- Status: open
- Area: leverage
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/agent/runner.py` (notes/diary command handling around create/edit/reset/delete/write/list)

## Problem
Assistant-emitted note/diary commands are handled in `AgentRunner`, but past-action recording is inconsistent. For example, `list_diary` records a compacted JSON result into `past_actions_svc`, while `write_diary` only logs and does not record a past action. Note commands (`create_note`, `edit_note`, `reset_note_lifetime`, `delete_note`) also appear to be logged but not consistently recorded as past actions in the same way. This makes it harder for humans/simulator observers to reconstruct what the agent did (violating the “observe output”/simulator observability intent).

Concrete refs (from current runner flow):
- `list_diary`: builds `result = {"entries": ...}` and calls `past_actions_svc.record_action(agent_id, "assistant", json.dumps(result))` when present (records the listed entries payload, truncated per entry).
- `write_diary`: calls `diary_svc.append_diary(...)` and logs; no `record_action` call shown in that branch.
- `create_note`/`edit_note`/`reset_note_lifetime`/`delete_note`: mutate notes/tabs and log; no uniform `record_action` for the command outcome in the reviewed branches.

## Why it matters (vision link)
VISION.md (auditor lens, observability): “anything unobservable via the simulator.” Past actions are a core observable trace; silent command consumption breaks parity of what a human can step through and audit. Testing rules emphasize observed sessions over brittle asserts, so traces must be faithful.

## Suggested fix
One-session, core/app-adjacent:
1. Define a small, consistent policy: for each consumed note/diary command record a compact past action (e.g. `{"cmd":"write_diary","ok":true}` or include a short excerpt/hash, never full large bodies in past actions).
2. Add `past_actions_svc.record_action(...)` calls in `write_diary`, `create_note`, `edit_note`, `reset_note_lifetime`, `delete_note` branches with compact payloads (respect existing truncation/compaction norms).
3. Keep payloads small (use summaries) to avoid reintroducing bloat; prefer reusing `apps/_lib/output.compact_for_past_action` style patterns where applicable.
4. (Inventive) Add a lightweight “command audit” helper in runner that records all consumed commands in a uniform shape (command name + minimal args/result flags) so future commands can’t drift unnoticed.

## Builder notes
(leave empty; builder fills in what it did + commit)