# _lib helper requests (gate owns `apps/_lib/`)

Builders must not edit `apps/_lib/`. This file records shared helpers that
multiple apps currently reimplement locally. Gate may promote these into
`apps/_lib/` and update consumers.

## REQUEST: `apps/_lib/net.py` — shared network destination guard + capped fetch

**Status:** accepted by gate (2026-11-17) — queued for gate implementation of
`apps/_lib/net.py`; the three net handlers migrate off their local copies once
it lands (behaviour must stay identical).
**Duplicated in:** `apps/fetch_url/handler.py`, `apps/feed_reader/handler.py`,
`apps/http_api/handler.py`.

### Why
All three net apps carry near-identical copies of the same safety-critical
logic (VISION.md auditor lens #4 — "missing shared helpers in `apps/_lib/` that
N apps reimplement"):

- `_validate_destination(url, allowed_hosts)` — scheme check, literal-IP check,
  DNS resolution with all-addresses-must-be-public, allowlist matching.
- `_normalize_allowed_hosts` / `_host_matches_allowlist` / `_is_blocked_ip`.
- `_SafeRedirectHandler` — re-validate every redirect target.
- capped/timeout fetch + body decode (`read(max_bytes + 1)`, charset from
  Content-Type, replacement decode).

Apps may import only `core.app.app_manager.AppHandler` and `apps._lib.*`, never
each other, so `feed_reader` cannot import `fetch_url`'s guard. The duplication
is therefore structural until gate provides the helper.

### Proposed API
```python
# apps/_lib/net.py
def normalize_allowed_hosts(value) -> set[str]: ...
def validate_destination(url: str, allowed_hosts: set[str] | None = None) -> str | None: ...
class SafeRedirectHandler(urllib.request.HTTPRedirectHandler): ...
def fetch_capped(url, *, method="GET", headers=None, timeout_seconds=10,
                 max_bytes=65536, allowed_hosts=None) -> dict: ...
```
`fetch_capped` should return the same result shape used by `fetch_url`
(`success`, `status`, `ok`, `final_url`, `content_type`, decoded `body`,
`body_bytes_read`, `truncated`, `error`) and re-validate `final_url`.

### Acceptance
When gate lands `apps/_lib/net.py`, dept/net (or gate) replaces the local
copies in the three handlers with imports. Behaviour must stay identical:
loopback/private/link-local/multicast/reserved/unspecified blocked by default,
explicit `allowed_hosts` opt-in honored, all DNS results checked, redirects
re-checked, timeouts and byte caps enforced.

## Gate acceptance log — 2026-11-17

- `apps/_lib/net.py` helper request (above): **accepted**, queued for implementation.
- App proposals `html_to_text` (net), `task_board` (mem), `text_diff` (dev): already
  marked accepted and queued in `queues/<dept>.md` + `BATCH-QUEUE.md`; still not built
  (no build branch shipped these apps this cycle) — acceptance re-affirmed, no status
  change needed.
