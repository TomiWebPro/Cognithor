# [P2] JSON-string→dict/list param coercion (`_parse_obj`/`_parse_list`) copied across four apps

- Status: done
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `apps/branch_gate/handler.py:64-85` (`_parse_obj`, `_parse_list`)
  - `apps/handoff_card/handler.py:60-70` (`_parse_obj`)
  - `apps/loop_control/handler.py:65-86` (`_parse_obj`, `_parse_list`)
  - `apps/plan_validate/handler.py:62-83` (`_parse_obj`, `_as_list`)

## Problem

Four handlers carry byte-identical param coercers that turn a JSON string into
a dict or list:

```python
# apps/loop_control/handler.py:65-86
def _parse_obj(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return {}

def _parse_list(raw):
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return []
```

This is distinct from #089, which covers numeric/bool coercion
(`coerce_int`) and tab-snapshot plumbing and whose proposed API does not parse
JSON. Four verbatim copies across pipeline/composition apps should be one shared
helper.

## Why it matters (vision link)

VISION.md:34: missing shared helpers in `apps/_lib/` that N apps reimplement.
Copy-pasted JSON coercion makes consistent error handling (e.g. malformed JSON)
hard to enforce and invites future drift as these apps evolve.

## Suggested fix

Gate adds `apps/_lib/params.py::as_dict(raw)` / `as_list(raw)` with the exact
behavior above (return `None` on malformed JSON, empty container on absent
input). Migrate the four apps to import them and delete local copies, keeping
each call site's existing fallback semantics. No behavior change; observe one
smoke per app with dict, JSON-string, and malformed-string params. Gate is sole
editor of `apps/_lib/`.

## Builder notes

Shared-helper issue (build/test): `apps/_lib/params.py` is gate-owned, so no
`_lib/` edit. The audit snapshot is partially stale: `branch_gate` and
`loop_control` both folded into `run_compose` (`proposals/merge/run_compose.md`);
`handoff_card` and `plan_validate` survived. AST audit of the live handlers:

- Behavior-identical with the issue's bodies: `handoff_card:60`
  `_parse_obj`, `plan_validate:75` `_parse_obj`, `run_control:38/48`
  `_parse_obj`/`_parse_list`, plus `context_audit:66`, `run_compose:41/51`,
  `run_diagnose:36/48`, `edit_plan:88`. No local change was warranted.
- Diverged variants that cannot be normalized locally without changing results:
  `code_gate:64` and `code_scan:109` accept and return a native `list` as well
  as a dict; `code_scan:102` falls back to `_str_list(raw)` for a non-JSON
  string; `edit_plan:73` returns `None` (not `{}`) for a non-dict scalar;
  `plan_validate:87` `_as_list` accepts tuples from parsed JSON.

Filed `REQUEST: apps/_lib/params.py — as_dict / as_list JSON-param coercion
(issue #122)` in `proposals/_lib-requests.md` with the exact proposed bodies,
all live exact/diverged call sites and gate-acceptance notes (migrate only the
exact-behavior sites; preserve every diverged caller's fallback policy). No
app-handler rewrite was safe, so no behavior-changing local edit was made —
consistent with the #105/#106 precedent. Distinct from #089 (`coerce_int`/
tab-snapshot), #111 (command-input normalizers), #131 (str-list coercion) and
#158 (JSON-line helper).

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`,
including the `code_gate`/`run_control`/`plan_validate` smokes); `python3 -m
pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures. No
`apps/_lib/`, core, README, BATCH-QUEUE or queue edits.

Commit: `fix: 122-shared-json-list-param-coercion-helpers`
