# [P1] Composed tab-state apps each reimplement `_field`/`_capped_value`/`_normalise_tab`/`_find_tab`

- Status: done
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `_field`: `apps/branch_gate/handler.py:93`, `apps/handoff_card/handler.py:92`, `apps/loop_control/handler.py:94`, `apps/scope_guard/handler.py:107`, `apps/stage_digest/handler.py:94`
  - `_capped_value`: `apps/branch_gate/handler.py:54`, `apps/handoff_card/handler.py:50`, `apps/loop_control/handler.py:55`, `apps/plan_validate/handler.py:52`
  - `_normalise_tab`: `apps/branch_gate/handler.py:138`, `apps/loop_control/handler.py:139`, `apps/scope_guard/handler.py:118` (variant `apps/handoff_card/handler.py:142`)
  - `_find_tab`: `apps/handoff_card/handler.py:160` (same shape used ad-hoc in the other apps)
  - `apps/branch_gate/handler.py:88` (`_state_from`)

## Problem

The five "tab-authoritative" compose apps each carry the same read-side state
bundle: read a field from a dict-or-record (`_field`), cap a JSON-safe scalar
with a truncation flag (`_capped_value`), JSON-decode a live-tab record and
normalize it (`_normalise_tab`), and find a tab by label/app_id (`_find_tab`).
Representative:

```python
# apps/branch_gate/handler.py:93-101
def _field(rec, name, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)
```

That is 4–5 verbatim copies of ~60 lines each. Per COORDINATION.md:5 apps may
not import each other, so the copies are structural until gate provides a
helper. `_capped_value` here is a JSON-safe *scalar* cap returning a
`(value, was_truncated)` tuple — distinct from #121's `_cap` (whitespace
collapse + char cap) and #105's `_cap_lines` (interface line cap).

Excluded to avoid duplicates: `_parse_obj`/`_parse_list` JSON coercion (already
#122) and the live open-tab read `_live_tabs` (covered by the accepted
`apps/_lib/tabs.py` request in `proposals/_lib-requests.md`). This issue is only
about the field/cap/normalize/find helpers above.

## Why it matters (vision link)

VISION.md:34 (Leverage — shared helpers N apps reimplement) and
COORDINATION.md:24 rule 2 (do not edit `apps/_lib/`; file a proposal request —
gate is sole editor per line 19). Verbatim copies invite silent divergence in
how tab state is interpreted.

## Suggested fix

Gate adds `apps/_lib/state.py` (or extends an existing module) exposing
`state_from(raw) -> dict`, `field(rec, name, default)`,
`capped_value(value, max_chars) -> (value, truncated)`,
`normalise_tab(rec) -> dict`, and `find_tab(tabs, tab_label, app_id="")`, then
migrates the five apps to import them (behavior identical). Observe one smoke
per touched app that tab state and capped output are unchanged.

## Builder notes

Shared-helper issue (build/test): `apps/_lib/` is gate-owned (COORDINATION.md
line 19), so no `_lib/` edit. Audited the live tree with AST extraction; the
snapshot is partly stale — `branch_gate`/`loop_control`/`scope_guard` were folded
into `run_compose`, `plan_validate` keeps only `_capped_value`, and
`handoff_card` + `stage_digest` survive. The five-helper bundle is still
duplicated across ~13 live apps.

- **Verbatim, safe for gate to migrate as-is:** `field` in `handoff_card:92`,
  `stage_digest:94`, `api_diff:449`, `edit_plan:103`, `regression_proof:234`,
  `launch_decision:734`, `run_compose:164`, `run_control:97`, `data_profile:141`,
  `agent_chat:93`, `context_audit:78`; `capped_value` in `handoff_card:50` and
  `plan_validate:66` (byte-identical).
- **Diverged — keep local:** `repo_map._field` (`.get`-less `name in rec`),
  `launch_decision._capped_value` (NaN/inf special case + `_cap`),
  `regression_proof._normalise_tab` (`str(... or "")` labels),
  `data_profile._normalise_tab` (`max_chars` param), `toolchain_probe`'s
  `_tab_field` variant, and the `*_state_from` own-tab resolvers.
- **One real drift fixed locally:** `apps/handoff_card/handler.py::_normalise_tab`
  now accepts already-decoded dict params (as `edit_plan:114` and
  `toolchain_probe:421` do). Previously `json.loads(dict)` raised `TypeError`
  and silently returned `params = {}`, dropping tab state from a context record.
  JSON-string params and rendered output are unchanged.

Filed `REQUEST: apps/_lib/state.py — state_from / field / capped_value /
normalise_tab / find_tab (issue #129)` in `proposals/_lib-requests.md` with the
verbatim bodies, the exact vs diverged call sites, and gate-acceptance notes.
Out of scope: `_parse_obj`/`_parse_list` (#122) and the live-tab read
(accepted `_lib/tabs.py` request). Distinct from #089/#111/#121/#122/#131/#142/
#158/#159.

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`,
including the `handoff_card` smoke); `python3 -m pytest
tests/test_apps_file_search.py -q` → 3 passed, no new failures. No `apps/_lib/`,
core, README, BATCH-QUEUE or queue edits.

Commit: `fix: 129-shared-compose-tab-state-helpers`
