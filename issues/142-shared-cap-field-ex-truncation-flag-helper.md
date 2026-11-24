# [P2] `_cap_ex` (collapse + cap + truncation flag) duplicated across five apps

- Status: done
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

Shared-helper issue (build/test): `apps/_lib/output.py` is gate-owned
(COORDINATION.md line 19), so no `_lib/` edit. Snapshot partly stale —
`evidence_passage` and `metric_reconcile` no longer exist, so the live core is
the three survivors (`source_diversity:81`, `field_extract:111`,
`provenance_check:70`) plus the `search_pool` variant, with ten more
behaviourally-similar `(v, n)` copies in the wider family (documented for gate).

The three survivors already carried the exact proposed `_cap_ex` body; each got
an in-code `#142` stand-in note. The real drift was `search_pool._cap_with_flag`,
whose flag `len(text) < len(raw.strip())` reported `False` when a field was
char-truncated and `True` for whitespace-only collapse — the opposite of the
shared helper's `truncate_text` flag, and it feeds the app's `truncated` output
via `_normalize_row`. Replaced it with the canonical `_cap_ex` (flag = `tr`),
made `_cap` delegate to it, and updated all four flag call sites.

Verified with a 52-case old-vs-new matrix (None/whitespace/tabs/newlines/long
runs/brackets/non-ASCII/numeric × caps 5/10/20/50): 0 output-text changes, 0
flag changes for the canonical apps; only `search_pool`'s flag changed (23
cases), always to the correct canonical value. All four live helpers are
AST-verified byte-identical and all 52 cases now agree cross-app.

Filed `REQUEST: apps/_lib/output.py — cap_field_ex (issue #142)` in
`proposals/_lib-requests.md` with the exact API, the four live sites, the wider
ten-copy family with the `None`-guard caveat, and gate-acceptance notes.
Distinct from #121/#105/#106/#158. No core, `_lib`, README, BATCH-QUEUE or
queue edits.

Verified: `python3 tests/sim_observe.py` exits 0; `python3 -m pytest
tests/test_apps_file_search.py -q` shows no new failures.

Commit: `fix: 142-shared-cap-field-ex-truncation-flag-helper`
