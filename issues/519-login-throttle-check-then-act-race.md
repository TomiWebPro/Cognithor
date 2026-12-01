# [P1] Login brute-force cap is a check-then-act race — concurrent burst bypasses 5/60s

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `api_service/routers/auth_router.py:14-16` (`_login_attempts`, `_LOGIN_RATE_LIMIT = 5`, `_LOGIN_RATE_WINDOW = 60`)
  - `api_service/routers/auth_router.py:19-28` (`_check_login_rate` — check/prune only, no lock)
  - `api_service/routers/auth_router.py:31-45` (`login` async route; check at `:37`, `await` at `:39`, record at `:43`)
  - `cli_service/server.py:205,249` (API default bind `0.0.0.0`)

## Problem

`POST /token` is an `async def` whose rate-limit check and attempt record are
split around a suspension point:

```python
# api_service/routers/auth_router.py:36-45
client_ip = request.client.host if request.client else "unknown"
_check_login_rate(client_ip)                             # :37 CHECK
body = await request.json()                              # :39 YIELDS to event loop
username = body.get("username", "")
password = body.get("password", "")
_login_attempts[client_ip].append(time.time())           # :43 RECORD
if not authenticate_user(config_mgr, username, password): # :45
```

`_check_login_rate` (`:19-28`) only reads/prunes the IP's list; the append
that enforces the cap happens later, after `await request.json()` at `:39`.
While request bodies are streamed, that `await` yields control. N requests
arriving in the same loop tick can therefore all execute `:37`, observe
`len < 5`, pass, and only then append at `:43`. The advertised 5-per-60s cap
is enforced only for *sequential* requests.

Concretely: a burst of ~50 concurrent `POST /token` calls from one
`client.host` gets ~50 password guesses instead of 5. The blocking bcrypt at
`:45` (`api_service/database.py:35-36`, default cost ~250 ms) then serializes
the guesses on the single event-loop thread — but it does not *reject* any of
them, so the attacker simply waits a few seconds for all 50 checks to finish.
No lock spans check → append, and `_login_attempts` is a plain
`defaultdict(list)` (`:14`), so there is no mutual exclusion to close the
window.

This is distinct from open #517 (which concerns *which* requests count —
success vs. failure) and #518/#220 (which concern unbounded dict *growth* and
key eviction). Neither addresses concurrent circumvention of the cap.

## Why it matters (vision link)

`VISION.md:8` — "security is JWT + AES-256-GCM": a bypassable brute-force cap
breaks the JWT boundary for every agent. `VISION.md:26-27` — "Safe by default
... timeouts enforced"; a cap that collapses under concurrency is not a safe
default, especially with the API bound to `0.0.0.0` by default
(`cli_service/server.py:205,249`). `VISION.md:31` names auth flaws as a
first-class audit lens. Frozen-core exception (`VISION.md:12-15`): the defect
is the auth route itself, so no app-shaped fix exists.

## Suggested fix

One session, frozen-`api_service` exception:

1. Replace the split check/append with a single atomic helper (e.g.
   `check_and_record(ip)`) that prunes the window, tests the 5-per-60s limit,
   and appends under one `threading.Lock`, and call it **before** the first
   `await` at `:39` so no suspension point sits inside the critical section.
2. Apply the same bounded-lock protection to the prune in `_check_login_rate`
   so eviction and the concurrent-appending path cannot interleave.
3. Keep the 429 status, detail text and 5-per-60s policy unchanged; do not
   bundle with the success-vs-failure fix in #517 or the memory-bound work in
   #518.
4. Observe, don't assert (`agent.md:29-37`): with a FastAPI `TestClient`, fire
   ~50 concurrent `POST /token` from one ASGI `client.host` and READ the
   results — at most 5 may reach bcrypt; the rest must get 429. Then confirm
   the sequential 429 expiry still works. Run `python3 tests/sim_observe.py`
   and read the full output.

No `core/`, app, or `apps/_lib/` change.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

