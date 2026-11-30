# [P2] App discovery never removes registry rows for deleted app directories

- Status: open
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `apps_service/database.py:220-270` — scans and registers manifests/handlers without reconciling missing directories
  - `core/app/list_apps.py` — renders registry rows to the agent
  - `issues/330-register-app-phantom-capability.md` — related DB-only phantom registration
  - `issues/261-dangling-app-ids-in-handoffs.md` — related deleted IDs in handoffs

## Problem

When an app directory is deleted or consolidated, an existing database can retain its registry row. The live source tree has 74 apps, but an upgraded database may still advertise removed apps to agents and the frontend.

## Why it matters (vision link)

`VISION.md:20-25` depends on a lean, accurate app catalog. Stale capabilities waste context, confuse users, and can produce installable apps with no handler.

## Suggested fix

Make discovery a reconciliation pass: mark missing apps unavailable or remove their registry rows according to a documented migration policy, while preserving per-agent installation history if needed. Surface the reconciliation result and test upgrade-from-old-DB behavior.

Non-duplication: #330 prevents manufacturing phantom registrations; #261 fixes emitted handoffs. Neither prunes stale rows after deletion.

## Builder notes
