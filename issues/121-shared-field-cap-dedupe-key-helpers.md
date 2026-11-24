# [P2] `_cap`/`_norm` field-cap and dedupe-key helpers copied across eight apps

- Status: done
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

Shared-helper issue (build/test): `apps/_lib/output.py` is gate-owned, so no
`_lib/` edit. The eight named app dirs no longer exist as such — gate's SPEC
merges folded `answer_draft`/`answer_review` → `answer`,
`claim_extract`/`claim_verdict`/`evidence_matrix`/`source_notebook` →
`evidence_synth`, and `query_planner` → `research_loop`; `source_rank` survived.
Audited the live equivalents with AST extraction:

- **No plain-slicing `_cap` remains.** The issue's `[:limit]` body is obsolete:
  every live field cap uses the `_cap_ex` pattern (collapse + `truncate_text(
  ..., marker="")` + truncation flag) in `answer`, `claim_audit`,
  `evidence_synth`, `research_loop`, `code_gate`, `change_brief`,
  `temporal_audit`, `source_appraisal`, `source_dedup`, `field_extract`,
  `generality_audit`, `provenance_check`, `source_diversity`, `diagnose`, or
  calls `truncate_text` directly (`source_rank`, `relevance_score`). With an
  empty marker `truncate_text` appends `" (N more chars)"`, so converting these
  to the issue's plain-slicing body would change rendered output — no local
  change made. This flag-bearing variant belongs to #142 (`cap_field_ex`).
- **Dedupe `_norm` copies are live.** `answer._norm_id` already casefolds;
  `evidence_synth._norm` used `.lower()`, a real drift from the requested
  `norm_key` semantics. Local fix applied at `apps/evidence_synth/handler.py:48`:
  `.lower()` → `.casefold()`, with a comment tying it to #121. ASCII dedupe
  keys are unchanged; non-ASCII keys now agree with `answer._norm_id`.
  `source_dedup._norm_id` adds token-split + cap (app-specific), left alone.

Filed `REQUEST: apps/_lib/output.py — cap_field + norm_key (issue #121)` in
`proposals/_lib-requests.md` with the exact proposed bodies, the live call sites,
the obsolete-snapshot caveat and gate-acceptance notes (do not migrate flag-
bearing `_cap_ex` callers to plain slicing; coordinate with #142). Distinct from
the #015/#050/#089/#105/#106/#120 requests.

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`,
including the `evidence_synth` smoke); `python3 -m pytest
tests/test_apps_file_search.py -q` → 3 passed, no new failures. No
`apps/_lib/`, core, README, BATCH-QUEUE or queue edits.

Commit: `fix: 121-shared-field-cap-dedupe-key-helpers`
