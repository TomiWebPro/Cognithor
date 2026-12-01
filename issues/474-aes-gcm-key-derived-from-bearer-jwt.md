# [P1] AES-256-GCM payload key is SHA-256 of the bearer JWT sent in the same request

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `api_service/encryption.py:11-12` — `derive_key(jwt) = sha256(jwt.encode()).digest()`
  - `api_service/encryption.py:15-22` — `encrypt_payload()` uses that key directly as the AES-GCM key, with `None` as AAD
  - `api_service/middleware.py:35-43` — derives the key from the request's bearer token and decrypts the body with it
  - `api_service/middleware.py:61-69` — re-derives the same key to encrypt every 2xx/3xx response
  - `api_service/middleware.py:95-99` — `_extract_jwt()` reads that token from `Authorization: Bearer <jwt>`
  - `api_service/auth.py:11,67-90` — the same header is the sole authentication credential
  - `api_service/database.py:27,100` — an `encryption_key` config slot is seeded but never used anywhere (only redacted in `settings_router.py:17`), so no independent server-side key exists
  - `issues/360-frontend-plaintext-http-credentials-p1.md:7` — the companion frontend defaults to `http://localhost:4464`

## Problem

The application-layer AES-256-GCM "encryption" derives its key deterministically from the very
bearer token that travels in the `Authorization` header of the same request:

```python
# encryption.py:11-12
def derive_key(jwt: str) -> bytes:
    return hashlib.sha256(jwt.encode()).digest()

# middleware.py:35-38
jwt = _extract_jwt(request)          # Authorization: Bearer <jwt>
if jwt is not None:
    key = derive_key(jwt)            # key == sha256(token in this very request)
    ...
    plaintext = decrypt_payload(enc, key)   # middleware.py:43

# middleware.py:67-68
key = derive_key(jwt)
enc = encrypt_payload(resp_body.decode(), key)
```

Consequences, all observable from a single captured request:

1. **No confidentiality against the threat model encryption is meant to stop.** Anyone who
   observes one request on the wire — a passive eavesdropper, a proxy, or a log that records
   the `Authorization` header — already holds both the key (`sha256` of the token) and the
   ciphertext (`iv` + `data`), and can decrypt the request and the response body offline.
   No separate key material, keyring lookup, or rotation boundary is involved. With the
   companion frontend defaulting to plaintext HTTP (#360), this is a passive on-path
   decryption, not a theoretical one.
2. **The token is simultaneously the credential and the bulk-encryption key.** Stealing a JWT
   (from a log, browser history, or an existing credential-echo issue such as #153/#209/#252)
   grants both authenticated access and the ability to read that token's entire traffic.
3. **Ciphertext is not bound to a context.** `encrypt_payload()` passes `None` as AES-GCM AAD,
   so a captured response body can be replayed into a different endpoint/method or a different
   token version with the same key and still authenticate.

This is a different defect from every existing encryption issue: #223 covers only *unbounded
body buffering* in `EncryptionMiddleware` (it quotes `encrypt_payload()` purely as a memory
cost); #153/#209/#252/#282/#255 cover secret *echoes in API responses*; #108/#285 cover the
`/onboarding/passkey` disclosure; #219/#459 cover the encryption *toggle*, and #300/#168 cover
the *log/DB at-rest* layer. None names the key derivation or the fact that the key is sent
alongside the ciphertext. `grep -rn "derive_key\|sha256(jwt\|AESGCM\|key derivation" issues/`
returns no hit for this mechanism.

## Why it matters (vision link)

VISION.md:8 states "security is JWT + AES-256-GCM + optional SQLCipher", and VISION.md:26-27
requires "Safe by default ... no secrets in code". As built, the AES-GCM layer provides no
confidentiality against an observer of the request that carries it — the advertised protection
is decorative, and a stolen bearer token collapses authentication and payload encryption into
one credential. VISION.md:31 names "secrets" as the security lens. Frozen-core exception: API
middleware and encryption live outside any `apps/<id>` shape, so this cannot be an app-shaped
fix (the same exception used by #108/#153/#198/#300/#459).

## Suggested fix

1. Add a dedicated, rotatable server-side transport key that never leaves the server — reuse the
   currently-unused `encryption_key` config slot (or a keyring entry), and stop deriving the key
   from the request JWT. `derive_key()` should take that server secret, not the token.
2. Bind ciphertext to its context: pass method + path + token-version as AES-GCM AAD in both
   `encrypt_payload()` and `decrypt_payload()` so a captured body cannot be replayed elsewhere.
3. Keep the JWT strictly as an authentication credential; do not let token rotation/revocation
   double as payload-key rotation. Document that the middleware, not the client, owns the key.
4. Observe with an API `TestClient`: capture a raw encrypted request/response, then show that
   decrypting requires a secret absent from the wire bytes (a client holding only the bearer
   token can no longer decrypt), while a normal encrypted round-trip still succeeds. One smoke,
   read the output — no wording snapshots.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

