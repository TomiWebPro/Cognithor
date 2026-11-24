# [P0] CLI QR server serves the live API login password unauthenticated on 0.0.0.0

- Status: open
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `cli_service/interactive.py:1146-1148` (only opt-in gate: `Start QR code server (60s)?`)
  - `cli_service/interactive.py:1151-1164` (`_start_qr_server`; builds the credential blob)
  - `cli_service/interactive.py:1203` (`passkey_b64` interpolated verbatim into the HTML body)
  - `cli_service/interactive.py:1262-1276` (`QRHandler.do_GET` serves that HTML to any GET)
  - `cli_service/interactive.py:1281` (`HTTPServer(("0.0.0.0", port), QRHandler)`)

## Problem

`_start_qr_server()` base64-encodes the full `{host, port, username, password}` login blob and puts it in the HTML page, then serves that page from a server bound to **every interface** with **no authentication and no per-request token**:

```python
# cli_service/interactive.py:1160-1164
blob = json.dumps({
    "host": raw_host, "port": port, "username": username, "password": password,
    "encryption_available": True,
}, separators=(",", ":"))
passkey_b64 = base64.urlsafe_b64encode(blob.encode()).decode()

# cli_service/interactive.py:1203  (inside _make_html)
<p class="passkey" id="passkey" onclick="copyPasskey()">{passkey_b64}</p>

# cli_service/interactive.py:1262-1276
class QRHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/qr.png", "/onboarding/passkey.qr"):
            ... self.wfile.write(qr_bytes)
        else:
            remaining = max(0, int(deadline - time.time()))
            ... self.wfile.write(_make_html(remaining).encode())

# cli_service/interactive.py:1281
server = HTTPServer(("0.0.0.0", port), QRHandler)
```

The operator is told only that a QR code will be shown; they expect just a phone scanning the QR to receive credentials. Instead any host on the LAN — or the Internet if the port is forwarded — can `curl http://<lan-ip>:<port>/` during the 60-second window and base64-decode a working JWT login password. The port is the API port, so it is predictable. Base64 is encoding, not protection: the CLI itself decodes this exact structure.

This is distinct from #108 (`/onboarding/passkey` API endpoint): #108 added `Depends(get_current_user)` to the API router only, and its builder notes explicitly state that the local CLI onboarding path "generates the passkey from local config directly and does not call these API endpoints." This CLI-owned HTTP server was left untouched and remains anonymously reachable.

## Why it matters (vision link)

VISION.md:26-27 "Safe by default: `terminal` jailed, network calls capped, timeouts enforced, confirmations honored, **no secrets in code**"; VISION.md:31 security lens "…secrets." Anonymous network disclosure of the live login password nullifies the JWT/AES auth design the harness advertises at VISION.md:8.

## Suggested fix

CLI-layer fix (unavoidable — the leak is in `cli_service/`, not an app; VISION.md's frozen set is `core/`, `api_service/`, `endpoint/`, so this does not need a frozen-core exception):

1. Bind the QR server to `127.0.0.1` only, **or** require a random single-use token in the URL path (`/qr/<token>`) and 404 everything else.
2. Stop interpolating `passkey_b64` into `_make_html()` — serve only `/qr.png` (the QR already carries the credential); the click-to-copy text is the leak.
3. Prefer a short-lived ephemeral port over the real `api_port` so a predictable port cannot be scanned. Keep the 60-second deadline and the explicit opt-in confirm.
4. Observe (don't assert): with the server running, a plain `GET /` from another interface must return no credential; a scan of the QR must still yield a usable passkey. Verify #108's authenticated API path is unaffected.
