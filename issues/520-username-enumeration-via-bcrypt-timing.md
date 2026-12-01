# [P2] Username enumeration via bcrypt timing side channel on /token

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `api_service/database.py:196-203` (`verify_user` — early `return False` on unknown user)
  - `api_service/database.py:31-36` (`hash_password` / `verify_password` — default-cost bcrypt, ~250 ms)
  - `api_service/routers/auth_router.py:45-50` (identical 401 body for both failure cases)
  - `api_service/routers/auth_router.py:14-16` (5 attempts / 60 s window permits continued probing)

## Problem

`verify_user` short-circuits for an unknown username without doing any bcrypt
work:

```python
# api_service/database.py:196-203
def verify_user(self, username: str, password: str) -> bool:
    row = self._svc.query_one(
        "SELECT hashed_password FROM api_users WHERE username = ?", (username,),
    )
    if row is None:
        return False                                        # :202 -> ~1 ms
    return verify_password(password, row["hashed_password"]) # :203 -> ~250 ms
```

A miss returns in ~1 ms; a hit pays the full `bcrypt.checkpw` cost at `:203`
(default cost, `api_service/database.py:31-36`, ~250 ms). Both branches surface
the *same* response at `auth_router.py:45-50` — `401 "Incorrect username or
password"` — so the only oracle is response time. Over the network the ~250 ms
delta is trivially measurable, letting an attacker enumerate which usernames
exist before spending any password guesses. The 5-per-60s cap still allows
thousands of probes per address per day, enough to walk a small user list.

No existing issue covers this: #236 is about bcrypt's 72-byte limit causing
phantom users / 500s, #504 is about settings user routes blocking the event
loop, and #517/#518 concern the `/token` rate limiter's counting and memory
bounds. None mention timing or account enumeration.

## Why it matters (vision link)

`VISION.md:8` — "security is JWT ...": account enumeration is the
reconnaissance step that makes the brute-force surface in #517/#519 practical.
`VISION.md:26-27` — "Safe by default"; a login endpoint that leaks its user
table through timing is not a safe default. `VISION.md:31` — auth flaws and
secrets are a first-class audit lens. Frozen-core exception
(`VISION.md:12-15`): the leaking branch is in the API layer, so no app-shaped
fix exists.

## Suggested fix

One session, frozen-`api_service` exception:

1. Seed a fixed dummy bcrypt hash once at startup (e.g. a module-level
   `hash_password("not-a-real-password")` computed at import).
2. In `verify_user`, when `row is None` (`:201-202`), call
   `verify_password(password, _DUMMY_HASH)` before returning `False`, so the
   miss path pays the same work factor as the hit path.
3. Preserve the generic 401 and every response shape — do not introduce a
   distinct error for unknown users.
4. Observe, don't assert (`agent.md:29-37`): with a `TestClient`, time repeated
   logins for a known and an unknown username and READ the distributions —
   they should overlap; confirm a valid login still succeeds. Run
   `python3 tests/sim_observe.py` and read the full output.

No `core/`, app, or `apps/_lib/` change. Do not bundle with #236 (72-byte
limit) or #504 (settings-route event-loop blocking).

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

