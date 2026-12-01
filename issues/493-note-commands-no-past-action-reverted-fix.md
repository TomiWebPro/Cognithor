# [P1] Note commands leave no trace in the agent's own memory — the #052 fix was silently reverted

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `core/agent/runner.py:435-457` (`create_note`), `:458-493` (`edit_note`), `:494-527` (`reset_note_lifetime`), `:528-565` (`delete_note`) — all four mutate notes/tabs and append only an in-turn `visible_results` entry; none calls `past_actions_svc.record_action(...)`
  - `core/agent/runner.py:471-476` — comment asserts "Neither path records a note past action (#052/#180), so past-action parity is preserved", directly contradicting #052's Builder notes
  - `core/agent/runner.py:577-581` — contrast: `write_diary` *does* record a bounded assistant past action (`app_id="__diary__"`)
  - `core/agent/command_input.py:324-334` — `note_result()` is already the shared compact payload shape; it is used only for in-turn results, never persisted
  - `sim_agent_service/simulator.py:768-772, 808, 849, 885` — "Gate-unblock: … do not persist a past action that production never creates" / "No past action: main's runner records none for notes"
  - `issues/052-notes-diary-commands-inconsistent-past-action-recording-p2.md:28` (Builder notes) claims `_record_note_outcome()` was added; `git show 4da103a` deletes it

## Problem

All four agent-facing note commands change the agent's persistent memory and tab world, but neither dispatch path writes a cause row into `__past_actions__`. The simulator deliberately mirrors the hole instead of exposing it:

```python
# core/agent/runner.py:454-457
logger.info("Agent %s created note %s", agent_id, note_id)
visible_results.append({"command": "create_note", "data":
    note_result("created", note_id)})
consumed = True
# no past_actions_svc.record_action(...) anywhere in this branch
```

```python
# sim_agent_service/simulator.py:768-771
# Gate-unblock: main's AgentRunner logs note commands but records
# no assistant past action for them. Keep the in-turn result for
# the human in the simulator, but do not persist a past action
# that production never creates (sim==runner outcome parity).
```

This is a regression of a fix already marked **done**. Commit `27550ab` ("fix: #052 …") added `AgentRunner._record_note_outcome()` and wired it into the four successful branches; commit `4da103a` ("fix: unblock gate - revert core edits, sim-side note parity") deleted the helper and the simulator rows. #052 still carries Status: done and Builder notes describing the now-absent helper. So the two paths are in parity — but the parity is "both hide the mutation", and the only record that a human observer can replay is gone. There is no drift here (drift issues #277/#253/#418 cover different gaps), so a parity-only fix is not enough.

## Why it matters (vision link)

VISION.md:4-5 makes the rebuilt tab world authoritative and names rolling `past_actions` as one of three built-in memory tiers. VISION.md:22-23 requires a human to step into the agent's shoes; VISION.md:35-36 names "anything a human can't observe via the simulator" as the auditor's lens. A note can be created, edited, extended and deleted entirely from the agent's own brace-command surface, and `__notes__` shows the *result* — but nothing in the rebuilt world records that the agent did it or which action it performed. This is the same break already filed for REST writes in #320, on the agent-facing path, and it is worse because a previously-landed fix was reverted without reopening the issue.

## Suggested fix

Core-unavoidable (note commands are built-in core commands per agent.md:21; recording a consumed command's outcome is dispatch behavior, not an app capability), but bounded to one helper — restore the exact shape from `27550ab`:

1. Reintroduce `AgentRunner._record_note_outcome()` that emits one bounded assistant row reusing `note_result()` (`core/agent/command_input.py:324-334`): `{success, type: "notes", action: created|updated|extended|deleted, note_id[, max_interactions]}`, `app_id="__notes__"`, short summary. Store no title/body so rebuilt contexts stay lean.
2. Call it on the four *successful* branches only (`runner.py:455, 491, 525, 563`); keep owner-scoped no-ops/errors silent on both paths as today.
3. Mirror the same row in the four simulator branches, removing the "no past action" guards at `simulator.py:768-772, 808, 849, 885`, so the simulator remains the contract.
4. Reconcile the stale record: #052 is done but describes reverted code — its owner (not this audit) should reopen or supersede it with this issue.
5. Observe, do not assert (agent.md rule 1): in `python -m cli_service.server -s`, run `create_note` → `edit_note` → `reset_note_lifetime` → `delete_note`, then READ `__notes__` and `__past_actions__` — exactly one compact cause row per mutation, identical in production. Run `tests/sim_observe.py` and read the full output. No wording snapshots.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

