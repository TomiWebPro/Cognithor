# [P1] Fresh installs seed a hardcoded admin/admin login that headless start never rotates

- Status: done
- Area: security
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `api_service/database.py:109-113` (`_seed_defaults` seeds `admin`/`admin`)
  - `api_service/database.py:19` (`"api_host": "0.0.0.0"` default)
  - `cli_service/onboarding.py:35-36, 73-77` (`DEFAULT_ADMIN_PASS = "admin"`, `cmd_init` re-seeds it)
  - `cli_service/interactive.py:1077-1110` (`cmd_connection_info` is the only rotation path, and it is interactive-only)
  - `api_service/routers/settings_router.py:12-36` (`_validate_password` rejects weak passwords on explicit change but never forces rotation of the seeded account)
  - `api_service/routers/auth_router.py:31-58` (`/token` authenticates against the seeded row)

## Problem
On every fresh install, `ApiConfigManager.__init__()` calls `_seed_defaults()`, which does:

```python
# api_service/database.py:109-113
admin = self._svc.query_one(
    "SELECT id FROM api_users WHERE username = ?", ("admin",)
)
if admin is None:
    self.create_user("admin", "admin")
```

The same hardcoded credential is seeded by `cli_service/onboarding.py:74` (`create_user("admin", "admin")`) with only a printed "change the default password in production!" warning. The only code that actually rotates it — `cmd_connection_info()` (`cli_service/interactive.py:1096-1108`) — runs solely through the interactive CLI menu.

A headless `uvicorn api_service.main:app` (the normal deployment path) therefore exposes a working `admin`/`admin` login on `0.0.0.0:4464` indefinitely. Nothing in the startup path forces rotation, and `_validate_password` only checks passwords the user explicitly submits. This is a known, publicly documented credential, not a randomly generated one — the seed at `database.py:101` already uses `secrets.token_hex(32)` for `secret_key`, so the weak default is an avoidable choice.

## Why it matters (vision link)
VISION.md:27 "Safe by default: ... confirmations honored, no secrets in code" and the security lens at VISION.md:31 "...secrets." A shipped, network-reachable default credential nullifies the JWT/AES security model described at VISION.md:8; it is the lowest-effort path to full authenticated access, including the secret-disclosure endpoints.

## Suggested fix
Core-layer auth bootstrap change is unavoidable (the leak is in the API seed logic, not an app); flag the exception like issue #108 did. In one session: generate the initial admin password with `secrets.token_urlsafe(...)` at seed time and surface it only through a one-time setup token/CLI step, OR refuse to serve until the default credential is rotated. Ensure the headless start path cannot leave `admin`/`admin` valid. Observe with a fresh temp DB that `POST /token` with `admin`/`admin` is rejected after startup.

## Builder notes
Fixed in commit `fix: #152 ...` (api_service/database.py +
cli_service/onboarding.py). Core-layer change was unavoidable (the leak is in
the API seed logic, not an app) — flagging the frozen-core exception like #108.
`_seed_defaults` now creates the fresh-install admin with
`secrets.token_urlsafe(32)` and prints the one-time `[BOOTSTRAP]
username=admin password=...` triple to stdout (visible in headless logs);
`cmd_init` no longer seeds admin/admin and instead surfaces the manager's
bootstrap password. Pre-existing DBs are untouched (no lockout) but emit a
loud stderr warning while the default credential verifies.
Verified with a fresh temp DB + TestClient on `/token`: admin/admin -> 401,
bootstrap password -> 200 with bearer token; bootstrap password visible in
seed stdout; simulated legacy DB (planted admin/admin) prints the warning and
keeps working. `cmd_init` itself not executed (it targets the real data dir);
its delta delegates to the verified seed path.
