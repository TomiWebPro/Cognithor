# [P2] Delimiter-splitting string-list param coercion (`_str_list`) duplicated across three apps

- Status: done
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/call_site_audit/handler.py:50` (`_str_list`)
  - `apps/scope_guard/handler.py:63` (`_str_list`)
  - `apps/test_scaffold/handler.py:46` (`_str_list`)

## Problem

Three apps reimplement "coerce a param into a case-preserving, deduped list of
stripped strings" — split a list/tuple/set or a comma/newline string, strip,
drop empties/duplicates, preserve case. Minor drift is already present
(`test_scaffold` additionally accepts dict keys; `scope_guard` routes values
through `_clean_str`), which invites further divergence.

This is distinct from #089 (numeric/bool coercion) and #122 (JSON-string →
list via `json.loads`): this helper is delimiter-splitting coercion of a
plain string into a string list.

## Why it matters (vision link)

VISION.md:34 (Leverage — shared helpers N apps reimplement) and
COORDINATION.md:24 rule 2 (gate owns `apps/_lib/`; file a proposal request).

## Suggested fix

Gate adds `apps/_lib/params.py::str_list(value, *, clean=None) -> list[str]`
with the documented behavior, then the three apps import it and delete their
local copies, preserving each call site's current behavior (dict-key handling,
sanitization). Observe one smoke per touched app that list params behave
identically.

## Builder notes
Fixed on `build/test` (2026-11-24) — de-drifting delimiter-splitting coercion, no
`apps/_lib/`/core edits (gate owns `_lib/`).
- The issue's third app (`scope_guard`) no longer exists — gate folded it into
  `run_compose`. Audited all five live `_str_list` copies instead:
  `call_site_audit:50`, `change_impact:78`, `code_scan:94`, `code_gate:54`,
  `test_scaffold:46`.
- De-drifted `code_scan` (removed a redundant pre-strip of split pieces) and
  `code_gate` (removed a redundant empty pre-filter) to the canonical
  base form used by `call_site_audit`/`change_impact`. `test_scaffold` keeps
  its documented dict-key handling. All five now carry a stand-in note;
  every call site's observable behavior is unchanged (12-case old-vs-new
  equivalence check across list/tuple/set, comma/newline strings, scalars
  and dicts → 0 mismatches).
- Filed the shared-helper request in `proposals/_lib-requests.md`:
  `apps/_lib/params.py::str_list(value, *, clean=None)` with the canonical
  body and a `clean=` hook for the per-app sanitization policy.
- Verify: `python3 tests/sim_observe.py` exited 0;
  `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
  failures. Commit: `fix: shared-str-list-param-coercion`.
