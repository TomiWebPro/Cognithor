# [P0] App-emitted `_update_tabs` params bypass the harness-key guard and persist forged `agent_id` / `_app_config`

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `core/app/app_manager.py:928-951` — `process_tab_operations`; the `_update_tabs` loop at `:943-951` forwards raw `tab_spec["params"]` to `update_tab_params`
  - `core/app/app_manager.py:1298-1319` — `update_tab_params`; blind `merged.update(params)` at `:1317-1319` with no reserved-key filter and no type guard
  - Contrast `core/app/app_manager.py:658-671` — `open_app` calls `strip_reserved_action_keys` (`:667-669`) then assigns the trusted `agent_id` (`:670`)
  - `core/agent/command_input.py:182-199` — `RESERVED_ACTION_KEYS` / `strip_reserved_action_keys`
  - Both dispatch paths funnel here: `core/agent/runner.py:800`, `sim_agent_service/simulator.py:277-278,633`
  - Regression pins: `tests/test_core_tab_ops_update_hardening_smoke.py:119-138` (forged keys), `:141-162` (malformed params abort the batch) — both `@pytest.mark.xfail(strict=False)`
  - Distinct from done #107 (`execute` funnel) and done #146 (`open_app` funnel); #064/#053/#097 concern no-op writes, blob caps and self-referential results, not reserved-key injection

## Problem

#107 and #146 established that model-influenced command dicts are untrusted and
close only two of the three tab mutators. The third funnel — app-emitted
`_update_tabs` — is still unguarded:

```python
# core/app/app_manager.py:943-951
for tab_spec in result.get("_update_tabs", []):
    existing = self._find_tab_by_app_and_label(
        agent_id, tab_spec.get("app_id", ""), tab_spec.get("tab_label"))
    if existing is not None:
        self.update_tab_params(existing.id, tab_spec.get("params", {}), agent_id=agent_id)
        self.refresh_interface(existing.id, agent_id=agent_id)

# core/app/app_manager.py:1317-1319
merged = {}
merged.update(old_params)
merged.update(params)          # forged agent_id / _app_config win; no guard
```

`open_app` strips harness-owned keys and re-stamps the trusted `agent_id`
(`app_manager.py:667-670`), but the update path does neither. Any handler that
reflects model-controlled values into `_update_tabs[].params` can therefore
persist a forged `agent_id` or `_app_config` into `agent_open_apps.params`.
Tab-authoritative handlers read those keys back through `_app_config_from`
(config resolver) and `params["agent_id"]`, so the forged values steer the
render-time data scoping that every jail / destination guard relies on — this
defeats the trust boundary #107/#146 were written to establish.

The same loop has no error boundary: `params` of `None`, a string or an int
makes `merged.update(params)` raise, aborting every later valid update in the
batch. Because both the production runner and the simulator call
`process_tab_operations`, this is simultaneously a security hole and a
simulator/runner parity break. The repository's own xfail tests pin both
behaviours as unfixed product bugs.

## Why it matters (vision link)

`VISION.md:26-27` requires "safe by default: ... confirmations honored, no
secrets in code" and `VISION.md:31` names trust/authority breaks as a
first-class audit lens. `agent.md:25` promises extension-only growth with a
frozen core; here a core tab mutator silently discards the harness's own
authority marker. `agent.md:38-42` makes the simulator the contract and says
both paths must funnel through `AppTabManager.process_tab_operations` — a guard
that exists at one funnel but not the other violates that contract.

## Suggested fix

Core-unavoidable (the guard lives in `AppTabManager`; no app can patch it):

1. In the `_update_tabs` loop (`app_manager.py:943-951`), coerce `params` to a
   dict and pass it through `strip_reserved_action_keys` before calling
   `update_tab_params`, mirroring `open_app` at `:659-670`. Re-stamp the trusted
   `agent_id` after stripping.
2. Skip malformed (non-dict) entries with a warning and continue the batch, so
   one bad entry cannot abort later valid updates
   (`test_core_tab_ops_update_hardening_smoke.py:141-162`).
3. Defence in depth: apply the same filter at the top of `update_tab_params`
   (`:1298`) so every caller is covered, not just this funnel.
4. Observe, don't assert: in `python -m cli_service.server -s`, open a labeled
   tab and push an `_update_tabs` entry carrying forged `agent_id` / `_app_config`;
   READ the rebuilt context and stored params — the trusted values must win,
   and a later valid update in the same batch must still apply. Run
   `tests/sim_observe.py` and read the full output.

## Builder notes

Fixed in one commit on `p0/exec` (`fix: 260 guard app-emitted _update_tabs harness keys`).

What changed (`core/app/app_manager.py`):
- `process_tab_operations` `_update_tabs` loop: non-dict entries and non-dict
  `params` are logged and skipped, so a malformed spec cannot abort later valid
  updates in the batch. Valid params are filtered against
  `RESERVED_ACTION_KEYS` (`agent_id`, `_app_config`, `_tab_label`) and the
  trusted acting `agent_id` is re-stamped before `update_tab_params`, mirroring
  `open_app` (#146).
- `update_tab_params`: defence in depth for every caller — `dict(params)` is
  filtered against the same reserved-key set before the merge. `dict(params)`
  deliberately keeps the existing pair-list contract and still raises the same
  `TypeError`/`ValueError` for scalar garbage at the low-level API (pinned by
  `test_core_tab_ops_type_edges_smoke.py`); the funnel rejects those earlier.
- Deliberate deviation from the issue's "use `strip_reserved_action_keys`":
  that helper drops **all** `_`-prefixed keys, which would erase app-owned tab
  state such as terminal's `_last_stdout`/`_last_exit_code` and break the
  app-composition contract. Only the three actual harness keys are removed, so
  terminal-style state still persists (covered by a regression test).

Evidence (observed):
- `python3 -m pytest -q tests/test_core_tab_ops_update_tabs_harness_keys_fix.py`
  → 11 passed: forged `agent_id`/`_app_config` are dropped from stored params,
  trusted `agent_id` wins, `None`/str/int/list params and a string `_update_tabs`
  entry are skipped while a later valid update in the same batch applies, app
  `_last_*` state survives, and direct `update_tab_params` filters the keys.
- `python3 -m pytest -q $(ls tests/test_core_tab_ops_*.py)` → 166 passed,
  7 xfailed, 4 xpassed; only the four pre-existing auditor baseline assertions
  in `tests/test_core_tab_ops_update_forged_key_baseline.py` (which pin the bug)
  are red, by the repo's KNOWN-BASELINE convention.
- `tests/test_core_tab_ops_update_hardening_smoke.py` xfails now XPASS, and
  `test_nondict_update_tabs_spec_raises_without_mutating` was renamed/updated to
  the documented post-fix expectation (clean skip, no mutation).
- `tests/test_apps_terminal.py` and the tab/app-manager smoke set pass, so
  terminal tab state and open/execute/close composition are intact.

Commit: `fix: 260 guard app-emitted _update_tabs harness keys` (hash reported in
the task summary).

