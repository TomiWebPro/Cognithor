# [P2] "  ... (truncated)" request-echo tail copy-pasted in 17 apps (2 condition variants, no helper)

- Status: done
- Area: leverage
- Found: 2026-11-30 by cognithor-audit (issue-finder)
- App/core paths:
  - Canonical tail `if <cond>: request_lines.append("  ... (truncated)")` in 17 handlers:
    - `apps/answer/handler.py:742-744`, `apps/change_brief/handler.py:543-545`, `apps/claim_audit/handler.py:832-834`, `apps/diagnose/handler.py:921-923`, `apps/evidence_synth/handler.py:866-868`, `apps/generality_audit/handler.py:620-622`, `apps/query_reformer/handler.py:501-503`, `apps/research_loop/handler.py:813-815`, `apps/source_appraisal/handler.py:582-584`, `apps/source_dedup/handler.py:671-673`, `apps/temporal_audit/handler.py:563-565` — guard reads persisted state: `if state.get("truncated"):`
    - `apps/field_extract/handler.py:419-421`, `apps/provenance_check/handler.py:482-484`, `apps/relevance_score/handler.py:346-348`, `apps/search_pool/handler.py:427-428`, `apps/source_diversity/handler.py:479-481`, `apps/source_rank/handler.py:325-327` — guard reads a local var: `if truncated:`
  - `apps/_lib/interface.py:35-53` — `build_interface()` does `lines.extend(request_lines)` verbatim; no request-tail helper exists
  - `apps/_lib/output.py:7-37` — owns `truncate_text` / `truncate_lines` (marker `"... [truncated output: N lines, M chars total]"`), but nothing that annotates a `request_lines` list
  - Distinct sibling issues (do not merge): `issues/245` (row-preview marker *inside* `success_lines`, `"... (rows truncated)"`), `issues/263` (marker appended to the **rendered string** tail after `truncate_lines`, `"... (interface truncated to keep the tab compact)"`), `issues/327` (`" (truncated)"` suffix on the `past_action_summary` **value**)

## Problem

Seventeen handlers independently append the identical human-visible "output
was capped" marker as a tail entry of the `request_lines` / `request` list that
feeds `build_interface()`:

```python
# apps/answer/handler.py:738-744 (representative; byte-identical marker in all 17)
request_lines = [
    f"  Stage: {last_stage}  Ready: {'yes' if ready else 'no'}  "
    f"Title: {_cap(state.get('title', ''), 120)}",
]
if state.get("truncated"):
    request_lines.append("  ... (truncated)")
request_lines.append("")
```

The marker string and placement are byte-identical in all 17, but the
**condition source has already forked**: 11 apps gate on persisted state
(`state.get("truncated")`), 6 gate on a local `truncated` variable. A policy
change to this signal (wording, emoji, an added cap count) must be applied 17
times, and the two guard families give the human two different readings of the
same "output was capped" event. This is a *request-line list entry*, not the
rendered-string tail (#263), the row preview (#245), or the summary value
(#327) — grep of `issues/` and `proposals/_lib-requests.md` finds no occurrence
of the exact `"  ... (truncated)"` request-tail marker and no REQUEST naming
this helper. `COORDINATION.md:5` forbids app-to-app imports and gate solely
owns `apps/_lib/` (`COORDINATION.md:19,24`), so there is no authoritative
place to fix the wording.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement"; N=17 here, with the condition source already split two ways.
The request block is rebuilt and rendered on every turn (`VISION.md:24-25`),
so a duplicated and divergent truncation signal misleads the human observing
through the simulator (`VISION.md:35`). Factoring the tail into `apps/_lib/`
keeps the next app a one-liner, entirely within extension-only growth
(`VISION.md:12-15`). This is a helper gap, not a core change.

## Suggested fix

App-shaped; gate owns `apps/_lib/` (`COORDINATION.md:19,24`), so a builder must
record a request and must NOT edit `_lib/` directly:

1. Record a request in `proposals/_lib-requests.md` for a helper in
   `apps/_lib/interface.py`, e.g.
   `append_request_tail(lines: list[str], truncated: bool, *, marker: str = "  ... (truncated)", blank: bool = True) -> None`
   that appends the marker and optional blank line, idempotently. Read the
   boolean from the caller so both condition-source families keep their current
   semantics; document one canonical marker wording.
2. In the same builder run (without touching `_lib/`), normalize the marker
   wording across all 17 call sites so the two guard families emit the same
   string, leaving each guard's source (`state.get` vs local) unchanged to
   preserve behavior.
3. After gate lands the helper, migrate all 17 call sites to it in one sweep;
   verify rendered output is unchanged byte-for-byte.
4. Observe in `python -m cli_service.server -s` (open → execute → READ context):
   trigger a capped render in one app from each guard family and confirm a
   single identical marker line, with no duplicate on repeated rebuilds.
   No `core/` change.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
