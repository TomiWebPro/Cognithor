# [P2] Four app handlers exceed the documented 900-line bloat budget

- Status: done
- Area: waste
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `apps/code_scan/handler.py` — about 1,045 lines
  - `apps/diagnose/handler.py` — about 967 lines
  - `apps/evidence_synth/handler.py` — about 910 lines
  - `apps/run_diagnose/handler.py` — about 908 lines
  - `apps/app_requirement_explaination.md` — app contract and lean-interface guidance

## Problem

Several consolidated multi-mode apps have grown beyond the project's own handler-size budget. Each file mixes parameter normalization, mode dispatch, domain logic, rendering, and state handling.

## Why it matters (vision link)

`VISION.md:24-25` says context bloat is the enemy and `VISION.md:34` asks for shared leverage. Monolithic handlers increase the chance of mode-specific drift and make audits/tests harder to target.

## Suggested fix

Split pure mode logic and shared helpers into app-local modules or `apps/_lib/` through the normal gate process. Keep the public manifest/handler contract stable. Add a size check to CI and observe each mode after refactoring.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.
