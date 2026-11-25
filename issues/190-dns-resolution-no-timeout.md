# [P1] DNS resolution (`socket.getaddrinfo`) is outside every network app's timeout budget

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/fetch_url/handler.py:128` in `_resolve_public_ips` (called at `:184` and `:318`); timeout applied only at `:202` / `:228`
  - `apps/http_api/handler.py:94` (caller `:147`; timeout at `:247`)
  - `apps/feed_reader/handler.py:95` (caller `:148`; timeout at `:283`)
  - `apps/web_search/handler.py:134` in redirect check (caller `:261`)
  - `apps/notify/handler.py:70` in `_validate_url` (flush loop `:197`)

## Problem

All five network apps validate a model/config-chosen hostname by calling `socket.getaddrinfo()` **with no deadline**, before any timeout is applied to the connection itself:

```python
# apps/fetch_url/handler.py:127-132  (byte-identical in http_api:93-98, feed_reader:94-99)
try:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
except socket.gaierror:
    return [], f"Could not resolve host: {hostname}"
except Exception:
    return [], f"Could not resolve host: {hostname}"
```

`getaddrinfo` has no timeout parameter and is synchronous. `timeout_seconds` is clamped and passed only to the transaction (`opener.open(..., timeout=...)` at `http_api:247`, `socket.create_connection` at `fetch_url:202`, `_single_pinned_request` at `fetch_url:228`), so a hostname served by an attacker-controlled or blackholing authoritative DNS makes the lookup block for the full resolver retry budget — or indefinitely if the resolver never answers. The advertised cap (e.g. `fetch_url` default 10 s, max 30 s) never engages because resolution happens first.

`web_search` and `fetch_url` re-resolve on every redirect hop (`web_search:134`, `fetch_url:318`), and `notify` resolves once per queued message (`:197`), so a single slow domain compounds across hops/messages. No `_update_tabs` failure or past-action is recorded while blocked, so the agent turn — and the human simulator turn — simply hangs with an unchanged tab.

Existing issues #054/#088/#092/#100/#174 govern **which IP** is connected to; #095 governs SQLite query execution time; #154 covers PDF/image worker timeouts. None places a deadline on the DNS lookup itself.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: … network calls capped, **timeouts enforced** …"; VISION.md:31 lists "missing timeouts" as a first-class security audit area. A network call advertised as capped can hang the harness indefinitely, which also violates the human-observability promise at VISION.md:22-23.

## Suggested fix

App-shaped, no frozen-core change (per COORDINATION.md rule 2, builders file `proposals/_lib-requests.md` and gate owns `apps/_lib/`):

1. Add a shared `apps/_lib/net.py` helper that resolves with a deadline, e.g. run `socket.getaddrinfo` in a daemon `threading.Thread` and `join(timeout=min(timeout_seconds, cap))`; on expiry return an error shaped like the existing `"Could not resolve host: …"` result so each app's current error path already renders it.
2. Route all five call sites through it: `fetch_url:128`, `http_api:94`, `feed_reader:95`, `web_search:134`, `notify:70`. Do not change result/redirect/allowlist shapes, pinned-IP behavior (#088/#174), byte caps, or credential-forwarding policy (#171).
3. Observe via `python -m cli_service.server -s`: a normal public fetch still works, and a hostname with a deliberately stalled resolver returns a bounded, visible error instead of hanging, in `fetch_url`, `http_api`, `feed_reader`, `web_search` and `notify`.

## Builder notes

Fixed on `build/test` in one commit (`fix: #190 bound DNS lookups in five network apps`).
All five call sites now route `socket.getaddrinfo` through an app-local
`_getaddrinfo_bounded()` helper that runs the lookup on a daemon worker and
`join(timeout=min(timeout_seconds, 5.0))`; on expiry it returns `None`, which
each caller maps to its existing observable error
(`Could not resolve host: …` / `Could not resolve webhook host: …` /
`Blocked redirect: could not resolve host …`). The effective deadline is the
app's clamped `timeout_seconds` (capped at 5 s); redirect/flush paths with no
local timeout use the 5 s cap. Allowlist, pinned-IP (#088/#174), byte-cap,
redirect and credential-forwarding (#171) behaviour is unchanged; normal
resolutions still return the same addrinfo results.

No gate-owned file was edited: `apps/_lib/` was left alone (the shared
`apps/_lib/net.py` bounded-resolver request for this issue is already filed in
`proposals/_lib-requests.md`; gate may consolidate these app-local copies when
that helper lands). No `core/`, `sim_agent_service/`, `api_service/`,
`endpoint/`, `README.md`, `BATCH-QUEUE.md` or `queues/` edits.

Observed directly on all five handlers with a deliberately stalled resolver
monkeypatched in: normal localhost lookup still returned `('127.0.0.1', 80)`;
the stalled lookup returned `None` in ~0.25 s with a 0.25 s budget instead of
hanging. Verification: `python3 tests/sim_observe.py` exit 0,
`OBSERVE SESSION COMPLETE`; `python3 -m pytest
tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` →
21 passed (same as baseline), no new failures. `py_compile` clean on all five
handlers.
