# [P1] Test suite has no API, provider/gateway, CLI, or onboarding coverage

- Status: done
- Area: leverage
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `tests/` — 74 app suites and 205 core/parity suites, but no API/provider/CLI/onboarding suites
  - `tests/conftest.py:1-9` — excludes the two script-style DB/key validators from pytest
  - `api_service/routers/` — 13 mounted routers, including auth, settings, providers, notes, diary, alarms, apps
  - `endpoint/` — universal gateway and provider transport

## Problem

The current suite is heavily weighted toward core command parity and app behavior. The externally exposed API, authentication/authorization, credential redaction, encryption middleware, provider transport, CLI startup, and onboarding paths have no maintained pytest coverage. Individual audit issues propose ad-hoc TestClient observations, but there is no regression gate.

The full run on `main` produced 1116 passes and one known #217 failure, yet that result says little about the API security boundary.

## Why it matters (vision link)

`VISION.md:8,26-31` makes JWT, encryption, provider routing, and safe defaults central. Those boundaries need automated tests more than additional wording snapshots of internal renderers.

## Suggested fix

1. Add FastAPI TestClient integration suites with temp DBs for auth, ownership, token revocation, encryption, settings/provider/app secret redaction, SSRF policy, timeouts, and run endpoints.
2. Add mocked-transport provider tests for templates, streaming bounds, usage parsing, fallback, and total deadlines.
3. Add CLI/onboarding smoke tests for init, server flags, simulator startup, and headless behavior.
4. Convert the DB/key validators into collectible tests or run them explicitly in CI.
5. Gate merges on the new suites.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.
