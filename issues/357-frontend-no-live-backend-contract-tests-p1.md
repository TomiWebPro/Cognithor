# [P1] Frontend has no live-backend integration suite and its API baseline predates the backend tip

- Status: done
- Area: drift
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `/home/tomi/Cognithorin/test/` — predominantly fake-HTTP widget/golden tests
  - `/home/tomi/Cognithorin/lib/services/api_service/api_documentation.md` — route audit baseline from 2026-11-20
  - `/home/tomi/Cognithor/api_service/routers/` — backend advanced through 2026-11-25
  - `/home/tomi/Cognithorin/lib/services/api_service/models.dart` — client response models

## Problem

The frontend has extensive tests, but they do not exercise a real Cognithor backend. Its API audit baseline is several days older than the current backend tip. New routes, response shapes, auth behavior, and the future run/event stream can drift without a failing client test.

## Why it matters (vision link)

The frontend is only trustworthy as an agent observer if it reflects the real backend world. Fake transports prove client expectations, not compatibility.

## Suggested fix

1. Add a CI integration job that starts the backend against a temp DB and runs Flutter integration/API contract tests.
2. Generate or validate the route matrix from FastAPI OpenAPI and compare it with frontend service coverage.
3. Test encryption, auth recovery, ownership, response models, and the run/event stream against the real server.
4. Record the backend commit used by each frontend contract baseline.

## Builder notes
Done: test/api_contract_test.dart (client paths subset of matrix; backend routes subset + HEAD==baseline when COGNITHOR_BACKEND set) + tool/contract-baseline.txt. Live check caught real drift (runs/cancel routes) -> RunService/AgentRunRecord + matrix rows added. flutter test 20 passed + 1 skipped (live needs env). Cognithorin 7ea4205.
