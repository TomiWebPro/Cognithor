# [P2] `_cap`/`_norm` field-cap and dedupe-key helpers copied across eight apps

- Status: open
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `_cap`: `apps/answer_draft/handler.py:49`, `apps/answer_review/handler.py:58`, `apps/claim_extract/handler.py:50`, `apps/claim_verdict/handler.py:58`, `apps/evidence_matrix/handler.py:42`, `apps/query_planner/handler.py:41`, `apps/source_notebook/handler.py:42`, `apps/source_rank/handler.py:41`
  - `_norm` (`_norm_id`/`_norm_name`): `apps/answer_draft/handler.py:55`, `apps/answer_review/handler.py:64`, `apps/claim_extract/handler.py:56`, `apps/claim_verdict/handler.py:64`, `apps/query_planner/handler.py:47`

## Problem

Eight handlers carry the same field-cap primitive, and five carry the same
dedupe-key normalizer, verbatim:

```python
# apps/answer_review/handler.py:58-65 (identical in 7 of 8 apps)
def _cap(value, limit: int) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]

def _norm(value) -> str:
    return " ".join(str(value or "").casefold().split())
```

`_cap` collapses all whitespace then caps by characters; `_norm` collapses
whitespace and casefolds for dedupe keys. `source_rank` has already silently
switched to `truncate_text`, so the copies are beginning to diverge.

These are distinct from the existing leverage issues: #105's `_cap_lines` is a
list-in/list-out *interface line* cap with a different marker; #106's helper is
control-char sanitization (a different transform on a different app set);
#089 covers numeric/bool coercion. None mentions this field-cap/dedupe-key pair.

## Why it matters (vision link)

VISION.md:34 leverage, plus VISION.md:25 "every wasted token ... is paid on
EVERY turn." Eight byte-identical copies of a text-normalization primitive is a
clear extraction target; one shared implementation ends the silent drift.

## Suggested fix

Gate adds to `apps/_lib/` (e.g. `output.py` or a new `text.py`)
`cap_field(value, limit) -> str` and `norm_key(value) -> str` with the exact
bodies above, then migrates the eight/five call sites to import them, deleting
local copies. No rendered-output change; observe one smoke per touched app that
capped fields and dedupe behavior are unchanged. Gate is sole editor of
`apps/_lib/`.

## Builder notes
(leave empty; builder fills in what it did + commit)
