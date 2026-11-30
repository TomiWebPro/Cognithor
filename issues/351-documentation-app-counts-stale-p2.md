# [P2] Status docs disagree with the live app catalog after consolidation

- Status: done
- Area: waste
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `agent.md:14` — claims 129 live apps
  - `README.md:20-103` — lists 82 IDs, including nine deleted apps and omitting `run_diagnose`
  - `BATCH-QUEUE.md` — 86 checked capabilities, including consolidated IDs
  - `apps/*/manifest.py` — source of truth: 74 live apps
  - `issues/261-dangling-app-ids-in-handoffs.md` — partially notes the mismatch but fixes handoffs only

## Problem

Documentation counts and tables were not fully reconciled after app consolidation. New contributors and automated agents cannot trust the stated app count or README catalog.

## Why it matters (vision link)

`VISION.md:24-25` treats wasted context as a recurring cost. Stale docs also cause builders to plan against nonexistent apps.

## Suggested fix

Generate the README app table and live counts from manifests in CI. Maintain an explicit consolidation map from old IDs to surviving modes. Update `agent.md`, `BATCH-QUEUE.md`, and proposal references to distinguish capabilities delivered from current app directories.

## Builder notes

- Live catalog is 74 apps (count of `apps/*/manifest.py`). The README table is
  now generated, not hand-maintained: `scripts/render_app_catalog.py` renders
  the marked block from the manifests (app_id, name, version, description,
  icon) and `--check` fails CI when it drifts. Regenerating removed the nine
  consolidated IDs (`contract_diff`, `contract_ledger`, `criterion_trace`,
  `param_bridge`, `plan_drift`, `replan`, `run_report`, `step_check`,
  `value_provenance`) and added the missing `run_diagnose`.
- `agent.md` now says 74 live app directories and explains that
  `BATCH-QUEUE.md` tracks 86 capability entries, 13 of which were consolidated
  into `answer` (4 `answer_*`) and `run_diagnose` (9). The stale "129 apps" /
  "132/132" / `run_log`/`run_budget` references are gone.
- `BATCH-QUEUE.md` gained a scope note distinguishing capabilities from
  directories.
- CI (`.github/workflows/ci.yml`) runs
  `python3 scripts/render_app_catalog.py --check` on every push/PR.
- Verified: `python3 scripts/render_app_catalog.py --check` → "README.md app
  catalog is current (74 apps)."
