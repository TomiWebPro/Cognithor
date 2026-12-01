# [P2] "interface truncated" marker post-processing duplicated (and already drifted) across 11 apps

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/context_audit/handler.py:401-402`, `apps/data_join/handler.py:431-432`, `apps/data_profile/handler.py:494-495`, `apps/handoff_card/handler.py:325-326`, `apps/plan_validate/handler.py:762-763`, `apps/recipe_book/handler.py:313-314`, `apps/stage_digest/handler.py:301-302` — guard uses `"[truncated" not in out`
  - `apps/csv_table/handler.py:294-295`, `apps/image_describe/handler.py:305-306`, `apps/pdf_reader/handler.py:316-317`, `apps/workflow/handler.py:249-250` — guard uses `"[truncated output" not in out` (already drifted)
  - `apps/_lib/output.py` — has `truncate_lines` / `truncate_text`, but no wrapper that appends the interface-level marker
  - Contrast: `issues/245` (open) covers the row-preview wrapper inside `success_lines` in a different 15-app set; `issues/105` (done) covers list-only `cap_lines`; `issues/142` (done) covers `_cap_ex` field caps; `issues/012` (done) covers general output truncation

## Problem

Eleven apps implement the same two-line tail of their interface renderer after
calling `truncate_lines`:

```python
# e.g. apps/context_audit/handler.py:401-402 (byte-identical in 6 other apps)
if was_truncated and "[truncated" not in out:
    out += "\n  ... (interface truncated to keep the tab compact)"
```

Four of the eleven (`csv_table`, `image_describe`, `pdf_reader`, `workflow`)
have already drifted to a different substring check (`"[truncated output"`), so
the same conceptual marker is now implemented two ways. This is the final
render step of the interface pipeline — the exact cost centre `VISION.md:25`
calls out because it is re-rendered every turn. `apps/_lib/output.py` owns the
underlying `truncate_lines` but exposes no wrapper that applies the marker, so
every app re-implements it and the copies are already diverging. This is
distinct from #245 (row-preview: join → indent → marker inside `success_lines`,
different app set), #105 (`cap_lines`, list-in/list-out, no char cap) and #142
(`_cap_ex` field flags).

## Why it matters (vision link)

`VISION.md:34` — missing shared helpers in `apps/_lib/` that N apps reimplement
is the leverage anti-pattern; here N=11 and the copies have already drifted.
`VISION.md:24-25` — context is rebuilt every turn, so duplicated presentation
logic in `generate_interface()` is paid repeatedly and inconsistent markers
give the human misleading signals about whether an interface was capped
(`VISION.md:35`, everything must be observable via the simulator).

## Suggested fix

App-shaped; gate owns `apps/_lib/` (COORDINATION.md:19,24), so builders must not
edit `_lib/` directly:

1. Record a request in `proposals/_lib-requests.md` for a shared
   `apps/_lib/output.py` helper, e.g.
   `finalize_interface(out, was_truncated, marker="... (interface truncated...)" )`
   that performs the idempotent substring check + append, and let gate land it.
2. Immediately (in the same builder run, without touching `_lib/`) normalize the
   drifted four to the canonical marker/guard so all eleven agree — this alone
   removes the observable inconsistency.
3. After gate lands the helper, migrate all eleven call sites to it in one
   sweep; verify output shape is unchanged.
4. Observe in `python -m cli_service.server -s`: trigger a capped interface in
   one app from each guard variant and confirm the same single marker text
   appears, with no duplicate marker on repeated rebuilds.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
