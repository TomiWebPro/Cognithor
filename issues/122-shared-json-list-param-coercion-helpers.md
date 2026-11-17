# [P2] JSON-string→dict/list param coercion (`_parse_obj`/`_parse_list`) copied across four apps

- Status: open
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
(leave empty; builder fills in what it did + commit)
