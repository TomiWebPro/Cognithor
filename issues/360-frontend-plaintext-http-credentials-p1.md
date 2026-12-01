# [P1] Frontend defaults to plaintext HTTP and sends credentials over non-loopback connections

- Status: done
- Area: security
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `/home/tomi/Cognithorin/lib/main.dart:44` — default `http://localhost:4464`
  - `/home/tomi/Cognithorin/lib/onboarding_screens/connect_screen.dart` — accepts manual/scanned backend URLs
  - `/home/tomi/Cognithor/api_service/api_documentation.md:67-80` — default HTTP base URL and plaintext login body
  - `/home/tomi/Cognithor/cli_service/server.py:248-269` — default bind host `0.0.0.0`

## Problem

HTTP is reasonable for loopback development, but the client also accepts arbitrary LAN/remote HTTP URLs and sends the username/password in plaintext to `/token`. JWTs and AES envelopes do not protect credentials before login, and a network attacker can capture or modify them.

## Why it matters (vision link)

`VISION.md:8,26-31` presents JWT and encryption as the security boundary. Plaintext credential transport defeats that boundary for non-loopback use.

## Suggested fix

1. Require HTTPS for non-loopback hosts by default.
2. Allow cleartext only through an explicit, visible development-only opt-in scoped to local/LAN addresses.
3. Use WSS for the future live event stream.
4. Document certificate validation and reverse-proxy TLS setup.
5. Test that a non-loopback HTTP URL is blocked or requires explicit confirmation before credentials are sent.

## Builder notes
Done: lib/services/connection_policy.dart (isLoopbackHost, requiresInsecureHttpConfirmation) + per-session opt-in dialog in connect_screen.dart before any credential-bearing probe/login over non-loopback plaintext HTTP. Cognithorin 7ea4205.
