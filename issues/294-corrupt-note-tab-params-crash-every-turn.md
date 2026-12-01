# [P1] Corrupt `__note__` tab params crash every turn on both dispatch paths

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:1026` — `sync_notes_tabs`: `params = json.loads(tab.params) if tab.params else {}` (unguarded)
  - `core/app/app_manager.py:1262` — `_increment_note_counts`: `params = json.loads(rec.params) if rec.params else {}` (unguarded)
  - `core/app/app_manager.py:1047-1063` — `advance_turn` calls both on every turn; `:1107,1121` — `get_agent_context` calls `sync_notes_tabs`
  - Contrast the guarded readers: `core/app/app_manager.py:539-545` (`_get_params_dict`), `:863-866` (`ensure_persistent_tabs`), `:1311-1316` (`update_tab_params`)
  - Regression pin: `tests/test_core_tab_ops_malformed_state_smoke.py:83-102` — `@pytest.mark.xfail(reason="product bug: sync_notes_tabs / _increment_note_counts call json.loads on __note__ params unguarded, so corrupt params crash get_agent_context on every turn")`
  - Distinct from done #240 (app-side `truncate_text` produces invalid JSON in `evidence_synth`/`research_loop`, a different code path) and #008/#026/#292 (note sync timing/bloat, not malformed params)

## Problem

Every other per-turn tab-param reader in `AppTabManager` tolerates a malformed
JSON blob. The two `__note__`-specific readers do not:

```python
# core/app/app_manager.py:1026
params = json.loads(tab.params) if tab.params else {}

# core/app/app_manager.py:1262
params = json.loads(rec.params) if rec.params else {}
```

A single `__note__` tab whose `params` is corrupt (stale/partial write, or a
direct service-DB write through the raw-SQL paths already tracked in #143 /
#163 / #196) makes `json.JSONDecodeError` escape from both `advance_turn` and
`get_agent_context`. It therefore repeats on *every* turn: there is no
per-tab exception guard, and both the production runner and the human
simulator call these methods. Once wedged, the agent cannot recover through any
command — `sync_notes_tabs` raises before any tool call can rewrite or close the
offending tab. `note_id` lookup at `:1027` / `:1263` never runs, so the note tab
is also silently orphaned from its note lifetime.

The xfail regression test creates exactly this state (one `UPDATE
agent_open_apps SET params = '{not-json}'`) and shows all three per-turn calls
raise.

## Why it matters (vision link)

`VISION.md:22-23` requires that a human can always step into the agent's shoes
through the simulator and see what the agent sees; a turn loop that raises
before `get_agent_context` returns gives the human nothing to observe and no
tool call to recover with. `agent.md:38-42` makes the simulator the contract —
here both paths fail identically, so the harness itself, not a single app, is
the broken component. `agent.md:25` promises zero core edits for new
capabilities; a malformed value in a *core-owned* system tab should never be
able to take down the harness.

## Suggested fix

Core-unavoidable (the crash is in `AppTabManager`'s per-turn path):

1. Replace both loads with the existing guarded accessor:
   `params = self._get_params_dict(tab.params)` (`:1026`) and
   `params = self._get_params_dict(rec.params)` (`:1262`). `_get_params_dict`
   (`:539-545`) already returns `{}` on `JSONDecodeError` / `TypeError` and
   handles non-string values.
2. With `{}` as the fallback, the `if nid:` / `if note_id:` guards at `:1028`
   and `:1264` skip the corrupt tab cleanly, so no note lifetime is ticked and
   the rest of the turn proceeds — matching the xfail test's expectation.
3. Observe, don't assert: in `python -m cli_service.server -s`, create a note,
   corrupt its tab's `params` as in the test setup, then drive a normal turn and
   READ the rebuilt context. The turn must complete, the `__note__` tab must
   render from the empty-params fallback, and other note tabs must keep working.
   Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

