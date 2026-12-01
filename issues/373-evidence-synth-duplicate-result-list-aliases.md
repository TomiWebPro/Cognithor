# [P2] evidence_synth emits every mode's main list twice (byte-identical `rows` + alias)

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/evidence_synth/handler.py:446-450` — verify: `"rows": checks, "checks": checks`
  - `apps/evidence_synth/handler.py:513-517` — notebook: `"rows": sources, "sources": sources`
  - `apps/evidence_synth/handler.py:568-571` — matrix: `"rows": questions, "questions": questions`
  - `apps/evidence_synth/handler.py:623-629` — cluster: `"rows": rows, "clusters": rows`
  - `apps/evidence_synth/handler.py:673-679` — verdict: `"rows": rows, "verdicts": rows`
  - `apps/evidence_synth/handler.py:777-784` — cite: `"rows": refs, "references": refs`
  - `apps/evidence_synth/manifest.py:47-70` — 13 outputs advertise both names

## Problem

Six of the eight modes return the exact same list under two keys. Measured by
calling `execute_evidence_synth` directly with 20 sources and 20 claims in
`cite` mode (`max_rows=20`, `max_chars=240`):

- `rows`: 1495 tokens, 20 refs
- `references`: 1495 tokens, 20 refs
- `rows == references` evaluates to `True` (byte-identical JSON)
- total result: 8992 tokens — so **2990 tokens (33%) are the same list twice**

The same duplication is present on small calls (cluster alias 145 tok, verdict
90, notebook 36, matrix 30), so every execute pays it. `extract` (:373-376) is
the only mode that returns just `rows`. The `verdict_params` list in `cluster`
(:619-621, :628) is a *different*, chained payload and is not part of this
defect. All internal consumers already use `rows` or derived params: the
`handoff` strings are built from `rows`, `vparams`, `sources` and `refs_block`
(:371, :404, :512, :619, :672, :775-776), never from the alias keys.

## Why it matters (vision link)

`VISION.md:22-23`: "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy." The
auditor's waste lens at `VISION.md:34` names "duplicate context" explicitly.
A 20-source cite turn pays ~1.5k tokens for a second copy of data the agent
already has in `rows`; across a 5–10 step research loop this compounds. This
is byte-level duplication, not a style or naming nit.

## Suggested fix

One session, app-shaped, no core edit:

1. In the six return sites above, drop the alias key and keep `rows` as the
   single canonical list (or, if an alias is genuinely needed for a live
   consumer, emit it as a short pointer/count rather than a full copy).
2. Update `apps/evidence_synth/manifest.py` outputs to advertise only the
   retained names, so the catalog stops promising two copies.
3. Add an assertion in `tests/test_apps_evidence_synth.py` that no alias key
   (`checks`, `sources`, `questions`, `clusters`, `verdicts`, `references`)
   appears in a successful execute result.
4. Observe in `python -m cli_service.server -s`: drive a small `cite` and a
   `cluster` call, confirm `rows` is intact and the `handoff` chain still
   pastes into the next mode.

## Builder notes
Verified on main 2026-12-02: fix present + targeted smokes green.

