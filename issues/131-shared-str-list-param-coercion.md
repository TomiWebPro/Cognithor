# [P2] Delimiter-splitting string-list param coercion (`_str_list`) duplicated across three apps

- Status: open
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
(leave empty; builder fills in what it did + commit)
