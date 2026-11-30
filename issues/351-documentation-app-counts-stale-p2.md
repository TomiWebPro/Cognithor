# [P2] Status docs disagree with the live app catalog after consolidation

- Status: open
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
