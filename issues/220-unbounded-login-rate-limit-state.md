# [P2] Unauthenticated login rate limiter grows without bound (per-IP keys never evicted)

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #13272)
- App/core paths:
  - `api_service/routers/auth_router.py:14` (module-level `defaultdict(list)`)
  - `api_service/routers/auth_router.py:19-28` (`_check_login_rate` prunes only the IP being checked)
  - `api_service/routers/auth_router.py:31-43` (`login` creates a key for every unseen `client.host`)
  - `cli_service/server.py:205,249` (API default bind `0.0.0.0`)

## Problem
The login throttle is an unbounded, unauthenticated-memory primitive:

```python
# api_service/routers/auth_router.py:14-24
_login_attempts: dict[str, list[float]] = defaultdict(list)
_LOGIN_RATE_LIMIT = 5
_LOGIN_RATE_WINDOW = 60

def _check_login_rate(ip: str) -> None:
    now = time.time()
    attempts = _login_attempts[ip]        # creates a permanent key for a new IP
    cutoff = now - _LOGIN_RATE_WINDOW
    _login_attempts[ip] = [t for t in attempts if t > cutoff]  # prunes THIS IP only
```

```python
# :36-43
client_ip = request.client.host if request.client else "unknown"
_check_login_rate(client_ip)
...
_login_attempts[client_ip].append(time.time())
```

Eviction happens only when the *same* IP makes another request. A one-off
request from an address leaves its key and timestamp list in the dict forever;
there is no periodic sweep, TTL on keys, LRU or global cap. Because the server
binds `0.0.0.0` by default, an unauthenticated caller who can vary the source
address (IPv6 scan from one `/64`, botnet, NAT pool churn) sends one
`POST /token` per address and permanently grows the map until the API process
OOMs — taking down every agent's gateway with it. Even a single IP that stops
after one attempt keeps its stale entry indefinitely.

## Why it matters (vision link)
VISION.md:26-27 "Safe by default: ... network calls capped, timeouts enforced"
and VISION.md:31 (security is a first-class audit area). An availability failure
in the API also breaks the human-simulation loop from VISION.md:22-23, since the
CLI/simulator depends on this service. The fix belongs in frozen
`api_service/`, like #194/#198.

## Suggested fix
Keep the 5-per-60s / 429 policy but bound the state:
1. In `_check_login_rate()`, periodically sweep all keys (e.g. when the dict
   exceeds a fixed multiple of the expected active set) and drop entries whose
   newest attempt is older than `_LOGIN_RATE_WINDOW`.
2. Cap distinct keys with an eviction policy for the oldest entry, so a flood
   of unique IPs cannot grow memory without limit even within the window.
3. Avoid `defaultdict` side effects on read: use `.get(ip, [])` for inspection.
4. Observe via the real API/TestClient: send many requests from distinct
   `client.host` values over time, confirm the map stays bounded and stale IPs
   disappear, and that 5 attempts from one IP still yield 429 while a later
   legitimate login succeeds. No `core/`, app or `_lib/` change.

## Builder notes
Fixed on `build/test` (commit `fix: 220-unbounded-login-rate-limit-state`). `api_service/routers/auth_router.py` only — no core, app, `apps/_lib/`, README, BATCH-QUEUE or queues edit; no shared helper needed (state is local to the router).
- Replaced the module-level `defaultdict(list)` with a plain `dict` guarded by a `threading.Lock`; `_check_login_rate` now inspects with `.get(ip, [])` so a rejected/unseen caller never creates a permanent key.
- Bound distinct keys at `_MAX_TRACKED_IPS = 10_000`: once the cap is reached `_sweep_stale()` drops keys whose newest attempt has aged out of the 60s window, and any remaining pressure evicts the least-recently-active key. `_prune()` reuses the same rolling-window cutoff everywhere.
- Attempt recording moved into a locked `_record_login_attempt()` (compacts the window before appending), so the check and the append cannot race with a sweep/eviction and never `KeyError` on an evicted IP. The 5-per-60s / 429 policy, error text and response shapes are unchanged.
- Observed with a real FastAPI `TestClient` (`api_service/main.py` router, `get_config_mgr` overridden, varying `x-test-ip` → ASGI `client.host`): with the cap lowered to 4, 12 unique IPs kept the map at ≤4 keys; a single IP still returned 401×5 then 429. Direct clock-driven observation confirmed stale keys are swept at the cap and a least-recent key is evicted under a fresh-IP flood.
- Verify: `python3 tests/sim_observe.py` exit 0; `python3 -m pytest tests/test_apps_file_search.py -q` shows no new failures.
