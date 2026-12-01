# [P1] `GET /providers` returns live `headers_template` / `body_template` credentials to every JWT holder

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `api_service/routers/providers_router.py:15-19` — `_redact_provider` scrubs only `api_key`
  - `api_service/routers/providers_router.py:26-32,35-44` — both GET routes return the redacted record to any authenticated caller
  - `endpoint/providers.py:133,148-155` — `body_template` is substituted into the request body and `headers_template` is merged verbatim into every outbound request
  - `issues/153-settings-endpoint-leaks-jwt-signing-secret.md` — the earlier redaction fix that named only `api_key`

## Problem
Provider templates are free-form, live configuration copied into every outbound request:

```python
# api_service/routers/providers_router.py:15-19
def _redact_provider(record) -> dict:
    data = dict(vars(record))
    if data.get("api_key"):
        data["api_key"] = REDACTED
    return data
```

`POST /providers` accepts arbitrary `headers_template` and `body_template` (open #183 documents that); nothing stops an admin from storing `{"Authorization": "Bearer <live token>", "x-api-key": "..."}` in the header template or a literal key in the body template. `HttpProvider` uses both on every chat request (`endpoint/providers.py:148` and `:133`), so both fields are live credentials. Both `GET /providers` and `GET /providers/{name}` return them verbatim to **every** holder of a valid JWT, not just the provider owner. #153 introduced redaction for `api_key` only, so an authenticated user can simply read the other secret-bearing fields instead.

## Why it matters (vision link)
VISION.md:27 — "no secrets in code", by extension no secrets in API responses; VISION.md:31 lists "secrets" as a security lens. VISION.md:8 makes JWT + AES-256-GCM the security boundary — returning provider credentials to any authenticated user defeats the provider-level authorization boundary and lets a low-privilege user act as a configured provider.

## Suggested fix
API-layer fix (same frozen-core exception as #153 — this is an auth surface, not an app capability):
1. Extend `_redact_provider` to also handle `headers_template` and `body_template`. Simplest safe form: redact both fields entirely in list/get responses. If keeping benign headers visible matters, redact only values whose header name matches `(?i)(authoriz|api[-_]?key|token|secret|password|credential)` and redact `body_template` wholesale (it is an opaque string that may embed any secret).
2. Apply the shared helper in both GET handlers (`:32` and `:44`) so list and detail cannot drift; leave PUT/POST write semantics unchanged so redacted values cannot clobber stored config (preserve #153's sentinel behavior).
3. Document the redaction in `api_service/api_documentation.md`.

Verify with an observation through the API test client: create a provider whose `headers_template` holds a sentinel bearer token and whose `body_template` embeds a sentinel key, then read both GET routes as an authenticated user — neither sentinel should appear, while non-secret fields and benign headers remain visible. Confirm a subsequent chat request still sends the real stored headers, i.e. redaction is response-only.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
