# [P2] Successful logins consume the brute-force budget — one user can lock out everyone behind a shared IP

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `api_service/routers/auth_router.py:14-16` (`_login_attempts`, `_LOGIN_RATE_LIMIT = 5`, `_LOGIN_RATE_WINDOW = 60`)
  - `api_service/routers/auth_router.py:19-28` (`_check_login_rate` — 429 at 5 entries)
  - `api_service/routers/auth_router.py:36-43` (key = `request.client.host`; append happens **before** authentication)
  - `api_service/routers/auth_router.py:45-50` (`authenticate_user` — the only success/failure branch)
  - `api_service/routers/auth_router.py:52-58` (token issuance — only reached on success)
  - `cli_service/server.py:205,249` (API default bind `0.0.0.0`)

## Problem

The login throttle counts **every** request that passes the rate check as an
attempt, including successful logins:

```python
# api_service/routers/auth_router.py:36-50
client_ip = request.client.host if request.client else "unknown"
_check_login_rate(client_ip)                              # :37 — 429 when len >= 5
body = await request.json()
username = body.get("username", "")
password = body.get("password", "")
_login_attempts[client_ip].append(time.time())            # :43 — unconditional
if not authenticate_user(config_mgr, username, password): # :45 — success/failure known only here
    raise HTTPException(status_code=401, ...)
```

The append at `:43` runs before the only branch that knows whether the
credentials were valid (`:45`). Five *legitimate* logins from one
`client.host` therefore cause the sixth request from that IP to be rejected
with 429 for 60 seconds — before the body is even parsed.

`request.client.host` is the sole key; the route never reads
`X-Forwarded-For`. Behind NAT, a corporate egress proxy, or a same-host
reverse proxy (uvicorn forwards `client.host` from loopback), **all users
share one key**. Consequences:

1. Any user who knows a valid password can issue five successful logins and
   deny every other user behind the same address the ability to authenticate
   for a minute, repeatably — an unauthenticated-adjacent, low-privilege DoS
   on the shared LLM gateway.
2. A single client doing rapid legitimate re-auth (CLI loops, SDK token
   refresh) locks itself out on its sixth call.

Open #220 concerned only the *memory growth* of this dict; its fix preserved
the "5-per-60s / 429" policy and never addressed which requests count as
attempts. No open issue covers this policy defect.

## Why it matters (vision link)

`VISION.md:8` — JWT is the security boundary; an attacker-controlled lockout
of that boundary breaks every agent. `VISION.md:26-27` — "Safe by default:
... network calls capped, timeouts enforced"; a throttle that punishes valid
credentials is not a safe default. `VISION.md:31` — auth flaws are a
first-class audit lens. `VISION.md:22-23` — the CLI/simulator depend on this
API, so a gateway lockout also breaks the human-simulation loop.

This lives in frozen `api_service/`, the documented exception used by #194,
#198 and #220; an app-shaped fix is impossible because the mutation is the
auth route itself.

## Suggested fix

One session, frozen-`api_service` exception:

1. Move the attempt append into the failure branch at `:45` so only attempts
   that fail authentication consume the 5-per-60s brute-force budget.
2. If successful logins must still be throttled, count them in a separate,
   much higher bucket (or whitelist `POST /token` successes from the
   brute-force counter) so a genuine user cannot lock out a shared address.
3. Keep the 429 status, error text and response shapes unchanged.
4. Observe with a real FastAPI `TestClient` (override `get_config_mgr`, vary
   `x-test-ip` → ASGI `client.host`): five successful logins followed by a
   sixth still returns a token; five bad passwords still return 429; a
   legitimate login from the same IP after the bad-password burst is still
   rejected until the window expires.

Do **not** bundle with the unbounded-state regression in #518 — that is a
separate memory-bound defect with a different fix. No `core/`, app, or
`apps/_lib/` change.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

