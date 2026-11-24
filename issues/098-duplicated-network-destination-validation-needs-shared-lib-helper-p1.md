# [P1] Network destination-safety validation copy-pasted across 3 apps; no shared `apps/_lib` helper

- Status: done
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/fetch_url/handler.py:47-151` (`_normalize_allowed_hosts`, `_host_matches_allowlist`, `_is_blocked_ip`, `_validate_destination`, `_SafeRedirectHandler`)
  - `apps/http_api/handler.py:46-137` (same five functions, duplicated)
  - `apps/feed_reader/handler.py:47-138` (same five functions, duplicated)
  - `apps/_lib/` (no shared network/destination helper)

## Problem
The SSRF / destination-safety policy is implemented as five near-identical functions plus a redirect handler **verbatim in three separate apps**. A diff of the blocks in `fetch_url` vs `feed_reader` shows only cosmetic differences (the copies have already begun to drift, e.g. `fetch_url` catches `socket.gaierror` explicitly while `feed_reader` folds it into a generic `except Exception`), and `http_api` is the same again.

Each app owns its own copy of:
- `_normalize_allowed_hosts` / `_host_matches_allowlist` (allowed-host config parsing/matching),
- `_is_blocked_ip` (private/loopback/link-local/multicast/reserved/unspecified checks),
- `_validate_destination` (scheme check, literal-IP check, `socket.getaddrinfo` resolution of all addresses, redirect/final re-check),
- `_SafeRedirectHandler` (validating every redirect target).

Consequence: any security fix to this policy must be applied in three places or the apps silently diverge. Two already-open issues are exactly this class of fix — `issues/088-fetch-url-dns-rebinding-toctou-p0.md` (TOCTOU between DNS check and connect) and `issues/092-web-search-redirects-bypass-destination-policy-p1.md` (redirect/destination policy) — and the relevant logic is duplicated here. This is the pattern VISION's "leverage" lens warns about: safety-critical logic reimplemented per app instead of living once in `apps/_lib/`.

## Why it matters (vision link)
- VISION.md area 4 (leverage): "missing shared helpers in `apps/_lib/` that N apps reimplement." Here N=3 and the duplicated code is a security boundary.
- VISION.md: "Safe by default: ... network calls capped ... no secrets in code." A single policy must be auditable and fixable in one place; three drifting copies weaken that guarantee and make simulator/runner observations app-dependent.
- `agent.md`: "Growth is extension-only... Apps import only `core.app.app_manager.AppHandler` + `apps._lib.*`." A shared net helper is the extension-only way for the next network app (there are already several) to inherit the same safety policy.

## Suggested fix
App-shaped, no core changes (per COORDINATION.md rule 2, `_lib/` is gate-owned — so builders file `proposals/_lib-requests.md` and gate lands the helper):

1. Add `apps/_lib/net.py` exporting a single implementation: `normalize_allowed_hosts(...)`, `host_matches_allowlist(...)`, `is_blocked_ip(...)`, `validate_destination(url, allowed_hosts)`, and a `SafeRedirectHandler` (or an `open_safe_url(...)` helper bundling opener + timeout + size cap).
2. Refactor `fetch_url`, `http_api`, and `feed_reader` to import and call the shared helper, deleting their local copies. Preserve each app's observable result/error shapes.
3. As part of consolidation, apply the pending policy corrections consistently (DNS-rebinding TOCTOU 088, redirect validation 092) once in the helper rather than per app.
4. Smoke-test each touched app via `python main.py -s` / `tests/sim_observe.py` (allowed fetch, blocked localhost/private target, blocked redirect) so all three expose identical policy behavior.

## Builder notes

App-local de-drift, no `apps/_lib/` edit (gate-owned). The shared helper this
issue asks for — `apps/_lib/net.py` — was already filed and gate-accepted in
`proposals/_lib-requests.md`, so I did not duplicate that request; I extended
it instead (added `resolve_public_ips(...)` to the proposed API and a #098
cross-reference).

Concrete local fix: the three net apps' destination policy had already begun
to drift — `fetch_url` was hardened under #088 with a canonical
`_resolve_public_ips` (resolve-once, all-addresses-public, explicit
`socket.gaierror` handling), while `http_api` and `feed_reader` still carried
two divergent inline `socket.getaddrinfo(..., proto=IPPROTO_TCP)` blocks.
Replaced both inline blocks with a local `_resolve_public_ips` copied from
`fetch_url`'s canonical version and made each `_validate_destination` delegate
DNS to it. Verified by AST that the three helper bodies are now identical
(scheme/literal-IP/allowlist/timeout/max-bytes/result shapes untouched). This
is a pure consistency refactor — observable policy results are unchanged;
#088's connection pinning stays app-specific to `fetch_url`.

Full cross-app de-duplication still awaits gate landing `apps/_lib/net.py`;
the acceptance note there says all three handlers migrate to imports with
behaviour byte-identical. No core/`_lib`/README/BATCH-QUEUE/queue edits.

Verified: `python3 tests/sim_observe.py` EXIT=0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` — no new failures.

Commit: `fix: 098-duplicated-network-destination-validation-needs-shared-lib-helper-p1`
