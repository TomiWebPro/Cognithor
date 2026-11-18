# [P2] `_cap_ex` (collapse + cap + truncation flag) duplicated across five apps

- Status: open
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/source_diversity/handler.py:81-87`
  - `apps/evidence_passage/handler.py:79-85`
  - `apps/field_extract/handler.py:63-69`
  - `apps/provenance_check/handler.py:70-76`
  - `apps/metric_reconcile/handler.py:66-72`
  - variant: `apps/search_pool/handler.py:77-87` (`_cap_with_flag`, computes the flag differently)

## Problem
Five handlers carry a byte-identical helper that collapses whitespace, caps with `truncate_text`, and returns a **truncation flag** used to populate a `..._truncated` output field:

```python
def _cap_ex(value, max_chars: int):
    """Return (capped single-line text, was_truncated)."""
    if value is None:
        return "", False
    text = " ".join(str(value).split())
    out, tr, _total = truncate_text(text, max_chars=max_chars, marker="")
    return out, tr
```

`search_pool` has a variant `_cap_with_flag` that computes the flag as `len(text) < len(raw.strip())` — already diverged from the `truncate_text` flag, evidence that the copies drift. This is distinct from #121: that issue's `_cap(value, limit) -> str` uses plain `[:limit]` slicing, has no truncation-flag return, and covers a disjoint eight-app set. None of the five apps above is in #121's list, and #121's proposed `cap_field` cannot serve callers that need the boolean flag.

## Why it matters (vision link)
VISION.md:34 leverage and VISION.md:25 "every wasted token … is paid on EVERY turn." Five identical collapse+cap+flag implementations (plus a diverged sixth) are a clear extraction target; one shared implementation ends the drift and keeps `truncated` output fields consistent.

## Suggested fix
Gate adds `cap_field_ex(value, max_chars) -> (str, bool)` to `apps/_lib/` (e.g. `output.py`) with the exact body above, migrates the five callers and the `search_pool` variant to import it, deleting local copies. Preserve rendered output (including `truncated` flags); observe one smoke per touched app that capped fields and flags are unchanged. Gate is sole editor of `apps/_lib/`.

## Builder notes
(leave empty; builder fills in what it did + commit)
