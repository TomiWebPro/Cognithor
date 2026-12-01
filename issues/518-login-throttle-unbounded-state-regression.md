# [P2] Login throttle's per-IP state is still unbounded on main — #220 fix absent from every branch

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `api_service/routers/auth_router.py:4` (`from collections import defaultdict`)
  - `api_service/routers/auth_router.py:14` (`_login_attempts: dict[str, list[float]] = defaultdict(list)`)
  - `api_service/routers/auth_router.py:19-28` (`_check_login_rate` prunes only the IP being checked)
  - `api_service/routers/auth_router.py:31-43` (`login` creates a permanent key for every unseen `client.host`)
  - `cli_service/server.py:205,249` (API default bind `0.0.0.0`)
  - `issues/220-unbounded-login-rate-limit-state.md:3,65-71` (marked `done`; builder notes claim the fix shipped on `build/test`)

## Problem

Issue #220 was closed as "done" with builder notes claiming a bounded
implementation (`threading.Lock`, `.get()` inspection, `_MAX_TRACKED_IPS =
10_000`, stale sweeping, LRU eviction) was shipped on `build/test`. That code
is **not present anywhere in this checkout**:

```console
$ git show main:api_service/routers/auth_router.py | sed -n '4,24p'
from collections import defaultdict
_login_attempts: dict[str, list[float]] = defaultdict(list)
...
    attempts = _login_attempts[ip]        # creates a permanent key for a new IP
    _login_attempts[ip] = [t for t in attempts if t > cutoff]  # prunes THIS IP only

$ git show build/test:api_service/routers/auth_router.py   # identical vulnerable version
$ grep -rn '_MAX_TRACKED_IPS\|_sweep_stale\|_record_login_attempt' --include=*.py .
# 0 matches
```

The live code is the original unbounded primitive:

```python
# api_service/routers/auth_router.py:14-24
_login_attempts: dict[str, list[float]] = defaultdict(list)
def _check_login_rate(ip: str) -> None:
    now = time.time()
    attempts = _login_attempts[ip]                          # creates a key on read
    cutoff = now - _LOGIN_RATE_WINDOW
    _login_attempts[ip] = [t for t in attempts if t > cutoff]  # prunes only this IP
```

Eviction happens only when the *same* IP returns. A one-off request from an
address leaves its key and timestamp list in the dict forever; there is no
periodic sweep, TTL, or global cap. Because the API binds `0.0.0.0` by
default (`cli_service/server.py:205,249`), an unauthenticated caller who can
vary the source address (IPv6 scan from one `/64`, botnet, NAT-pool churn)
sends one `POST /token` per address and permanently grows the map until the
API process OOMs — taking down every agent's gateway.

This is filed as a new issue rather than reopening #220 because the audit
channel only creates new files and never edits another run's issue
(`issues/README.md:11`, `COORDINATION.md:20`). It is **not** a duplicate of any
*open* issue: #220 is `done`, and its advertised fix is verifiably absent.

## Why it matters (vision link)

`VISION.md:26-27` — "Safe by default: ... network calls capped, timeouts
enforced" and `VISION.md:31` (security is a first-class audit lens). An API
OOM also breaks the human-simulation loop at `VISION.md:22-23`, since the CLI
and `python -m cli_service.server -s` depend on this service. Frozen
`api_service/` is the documented exception (`VISION.md:13-15`), as used by
#194/#198/#220.

## Suggested fix

One session, frozen-`api_service` exception — port the fix #220's builder
notes describe, for real:

1. Replace the module-level `defaultdict(list)` with a plain `dict` guarded by
   a `threading.Lock`; inspect with `.get(ip, [])` so an unseen or rejected
   caller never creates a permanent key.
2. Cap distinct keys (e.g. `_MAX_TRACKED_IPS = 10_000`): periodically sweep
   entries whose newest attempt has aged out of the 60s window, then evict
   the least-recently-active key under continued pressure.
3. Use one locked helper to compact-and-append so check and record cannot race
   with a sweep/eviction. Preserve the 5-per-60s / 429 policy and response
   shapes. (Keep the success-vs-failure counting question in #517 separate.)
4. Observe with a real `TestClient`: send many requests from distinct
   `client.host` values over time, confirm the map stays bounded and stale
   IPs disappear, and that five failed attempts from one IP still yield 429.
   Run `python3 tests/sim_observe.py` and read the full output.

No `core/`, app, or `apps/_lib/` change.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

