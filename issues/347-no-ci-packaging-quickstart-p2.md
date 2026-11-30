# [P2] Backend and frontend lack CI, packaging, pytest config, and a reproducible quickstart

- Status: open
- Area: leverage
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `/home/tomi/Cognithor` — no `.github/`, `pyproject.toml`, `setup.py`, pytest config, Dockerfile, or install/quickstart guide
  - `/home/tomi/Cognithor/README.md` — app catalog only; no setup/run instructions
  - `/home/tomi/Cognithorin` — no CI configuration; `pubspec.yaml:1-2` still has the default project description

## Problem

Both repositories have substantial code and tests but no reproducible build/test/release pipeline. The backend has a pinned `requirements.txt` but no package metadata or standard test configuration. The README does not explain installation or startup. The frontend has no CI workflow or release pipeline.

## Why it matters (vision link)

A local-first system still needs a trustworthy path from clone to running agent. Without CI and packaging, regressions such as the unmerged #217 fix can remain on `main`, and users cannot reproduce a known-good environment.

## Suggested fix

1. Add backend `pyproject.toml` with package/test configuration and declared optional dependencies.
2. Add GitHub Actions for backend pytest, simulator smoke, frontend analyze/test, and contract checks.
3. Write a quickstart covering prerequisites, database initialization, provider setup, API startup, simulator startup, and frontend connection.
4. Add versioning and release artifacts appropriate to the chosen deployment targets.
5. Verify the quickstart in a clean environment.

## Builder notes
