# [P2] Note commands diverge on corrupt `__note__` tab params — simulator dies on `delete_note`, runner dies on `edit_note`/`reset_note_lifetime`

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:874-882` (`delete_note` tab-close loop), `:877` — `tp = _j.loads(tab.params) if tab.params else {}` (unguarded)
  - `core/agent/runner.py:528-565` (`delete_note`), `:551-557` — the same load is guarded: `try: params = _json.loads(rec.params) ... except (ValueError, TypeError): continue`
  - `core/agent/runner.py:487` (`edit_note`), `:521` (`reset_note_lifetime`) — both call `_find_note_tab`
  - `core/agent/runner.py:806-813` (`_find_note_tab`), `:810` — `params = _json.loads(rec.params) if rec.params else {}` (unguarded)
  - `sim_agent_service/simulator.py:773-809` (`edit_note`, `:805` update), `:810-842+` (`reset_note_lifetime`) — neither parses any tab params, so both succeed on the same state
  - Distinct from open #294 (Area: vision, `core/app/app_manager.py:1026,1262` — the *per-turn* `sync_notes_tabs` / `_increment_note_counts` readers); this is Area: drift in the *command handlers*, with opposite outcomes rather than a shared crash

## Problem

Take a full stack with one open `__note__` tab whose `params` blob is malformed JSON
(a stale/partial write, or a direct service-DB write through the raw-SQL paths
already tracked in #143 / #163 / #196). Ask each dispatch path to run the three
note commands. They diverge in **opposite directions**:

- `delete_note`: the runner snapshots `list_open_apps` and guards the params load
  (`runner.py:553-556`), so it skips the corrupt tab, deletes the note and emits a
  clean `{"command":"delete_note","data":...}` result. The simulator's loop loads
  the same blob unguarded at `simulator.py:877`; `json.JSONDecodeError` escapes
  `_dispatch` entirely — no result, no `delete_note` outcome, no context refresh.
  A rehearsing human sees the session die where production sees a clean success.

- `edit_note` / `reset_note_lifetime`: the mirror image. The simulator only reads
  the note row (`simulator.py:798-805`, `:841+`) and never touches tab params, so
  it emits the normal `updated` / `extended` result. The runner calls `_find_note_tab`
  (`runner.py:487`, `:521`) to refresh the matching tab; that helper does an
  unguarded `_json.loads(rec.params)` at `runner.py:810`, so `JSONDecodeError`
  escapes `AgentRunner` after the note has already been mutated — the human's
  rehearsal succeeds, production raises mid-command.

`close_tab` itself is guarded with `try/except ValueError` on both paths; only the
params loads are asymmetric. This is a contract break, not wording drift.

Currently masked by open #294: both paths call `advance_turn` first
(`simulator.py:468`, `runner.py:138`) and `sync_notes_tabs`
(`app_manager.py:1026`) parses the same corrupt blob unguarded, so both crash
earlier in a full turn. #294's suggested fix guards only those per-turn readers
(`_get_params_dict`, `app_manager.py:539-545`) and does not cover these command
handlers, so this divergence becomes live the moment #294 lands.

## Why it matters (vision link)

`agent.md:38-42` Testing rule 3 is binding: "`_dispatch` must always accept
exactly what production `AgentRunner` accepts … treat that as a P0 bug."
`VISION.md:32` names simulator-vs-runner drift as the second audit lens;
`VISION.md:22-23` requires that a human can always step into the agent's shoes
and see what it sees. Rehearsing `delete_note` teaches one outcome while
production delivers the opposite, and vice versa for `edit_note` /
`reset_note_lifetime`, so the simulator stops being a faithful contract.

## Suggested fix

No core-design change; both edits are inside the two already-shared command paths.

1. `sim_agent_service/simulator.py:877`: replace the unguarded load with the
   guarded accessor the runner already uses —
   `tp = services["app_tab_mgr"]._get_params_dict(tab.params)` (`app_manager.py:539-545`
   returns `{}` on bad JSON/non-string) — or wrap it in
   `try: ... except (ValueError, TypeError): continue`, mirroring `runner.py:553-556`.
   Keep the success path byte-identical.
2. `core/agent/runner.py:806-813`: make `_find_note_tab` use the same guarded
   `_get_params_dict` at `:810` so corrupt params are skipped instead of raising.
   This restores parity for `edit_note` and `reset_note_lifetime` without changing
   their result payloads or the owner-scoped checks.
3. Observe, don't assert: with the corrupt-tab state from
   `tests/test_core_tab_ops_malformed_state_smoke.py`, drive `delete_note`,
   `edit_note` and `reset_note_lifetime` through both
   `python -m cli_service.server -s` and a direct `AgentRunner` call. For each
   command both paths must emit the same structured result and neither may raise.
   Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green. Command-handler halves verified; full-turn corrupt-params proof awaits #294 (still open).
