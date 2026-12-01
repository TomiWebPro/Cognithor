# [P1] DNS-rebinding pinned-opener machinery copy-pasted across 4 network apps; absent from proposed `apps/_lib/net.py`

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/http_api/handler.py:213-293` (`_with_port`, `_PinnedHTTPSConnection`, `_PinnedHTTPHandler`, `_PinnedHTTPSHandler`, `_build_pinned_opener`)
  - `apps/feed_reader/handler.py:194-274` (same six symbols)
  - `apps/notify/handler.py:129-213` (same six symbols)
  - `apps/fetch_url/handler.py:219,239,258` (divergent 4th copy: only `_PinnedHTTPSConnection` + `_single_pinned_request`)
  - `apps/_lib/` (no `net.py`; only `fs.py`, `interface.py`, `output.py`, `path_guard.py`)
  - `proposals/_lib-requests.md:186-196` (proposed `apps/_lib/net.py` API omits every pinned-opener symbol)

## Problem

The security-critical "connect to the validated IP while keeping SNI/certs for
the real hostname" machinery is duplicated verbatim in three handlers and a
fourth, divergent copy exists in `fetch_url`:

```python
# apps/http_api/handler.py:213 (byte-identical in feed_reader:194, notify:129)
def _with_port(ip: str, host: str) -> str:
    """Keep the port urllib supplies in ``host`` while substituting a pinned IP."""
    if ":" in host:
        if host.startswith("["):
            return f"[{ip}]:" + host.rsplit(":", 1)[1]
        return f"{ip}:" + host.rsplit(":", 1)[1]
    return ip

class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection to a pinned IP with SNI/certs for the real hostname."""
    def connect(self):
        self.sock = socket.create_connection(
            (self.host, self.port), self.timeout, self.source_address
        )
        ...  # wrap_socket(server_hostname=self._sni_host)
```

`diff` of `apps/http_api/handler.py:213-260` against
`apps/notify/handler.py:129-176` is empty (48 identical lines); `feed_reader`
carries the same block. `notify/handler.py:222` itself admits the gap:
"kept app-local because a shared net guard is tracked separately in
`proposals/_lib-requests.md`". That proposal's `apps/_lib/net.py` API
(`normalize_allowed_hosts`, `resolve_public_ips`, `validate_destination`,
`SafeRedirectHandler`, `fetch_capped`) does **not** include any pinned opener,
so the duplication has no migration path. Open #268 instructs the next builder
to copy the same pattern a fifth time into `web_search`.

## Why it matters (vision link)

VISION.md:34 — missing shared helpers in `apps/_lib/` that N apps reimplement.
This is not cosmetic: a fix to DNS-rebinding pinning (e.g. IPv6, port handling,
SNI) must be applied four times and has already drifted once — exactly the
"invites drift" failure mode the vision warns about, on the most
security-sensitive network code in the tree (VISION.md:26-27, 31).

## Suggested fix

Gate (sole editor of `apps/_lib/`) adds `apps/_lib/net.py` helpers for the
full pinned-opener stack: `_with_port`, a `PinnedHTTPSConnection` whose
`connect()` dials a resolved IP while wrapping TLS with the real SNI host,
`PinnedHTTPHandler`/`PinnedHTTPSHandler` factories, and
`build_pinned_opener(resolve, *extra)`. Extend the `proposals/_lib-requests.md`
API so `fetch_capped` uses it. Migrate `http_api`, `feed_reader`, `notify` and
the divergent `fetch_url` to import the shared helper and delete all four local
copies; update #268's suggested fix to use the helper instead of a fifth copy.
Observe one smoke per app through the simulator (open → execute → read
context) — no behavior change intended.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

