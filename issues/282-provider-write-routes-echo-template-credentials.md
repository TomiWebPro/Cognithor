# [P1] POST/PUT /providers echo live headers_template / body_template credentials (write-side counterpart of #209)

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/providers_router.py:15-19` — `_redact_provider` scrubs only `api_key`
  - `api_service/routers/providers_router.py:47-81` — `POST /providers` accepts `headers_template` (`:66`) / `body_template` (`:69`) and returns `_redact_provider(record)` at `:81`
  - `api_service/routers/providers_router.py:84-123` — `PUT /providers/{name}` does the same at `:108`, `:111`, returns at `:123`
  - `endpoint/providers.py:133,148-155` — `body_template` is substituted into the request body and `headers_template` merged into every outbound request
  - `issues/209-provider-templates-leak-credentials-in-get-routes.md` — open, GET-only, explicitly "leave PUT/POST write semantics unchanged"
  - `issues/252-apps-router-get-routes-leak-app-config-secrets.md`, `issues/255-apps-router-write-routes-echo-app-config-secrets.md` — the same GET/write split already filed separately for `apps_router`

## Problem

`_redact_provider` redacts only `api_key`:

```python
# api_service/routers/providers_router.py:15-19
def _redact_provider(record) -> dict:
    data = dict(vars(record))
    if data.get("api_key"):
        data["api_key"] = REDACTED
    return data
```

Both write routes accept and store arbitrary template fields, then serialize the resulting record through that helper:

```python
# :66, :69 (POST) and :108, :111 (PUT)
headers_template=payload.get("headers_template", ...),
body_template=payload.get("body_template", ...),
...
# :81 (POST) and :123 (PUT)
return _redact_provider(record)
```

An admin can legitimately store `{"Authorization": "Bearer <live token>", "x-api-key": "..."}` in `headers_template` or a literal key in `body_template`; `HttpProvider` merges both into every chat request (`endpoint/providers.py:133,148`). But the POST and PUT responses hand those values straight back verbatim to **any** holder of a valid JWT. Open #209 fixed only `GET /providers` and `GET /providers/{name}` (`:32`, `:44`) and states verbatim: *"leave PUT/POST write semantics unchanged so redacted values cannot clobber stored config."* A builder implementing #209 therefore leaves both write routes leaking. This is the same GET-vs-write gap already tracked as two issues for `apps_router` (#252/#255), but no issue names the provider write routes.

Note: `test_provider` error paths (`:156`, `:168-174`) surface raw exception strings from the provider, which is a separate concern and not the subject of this issue.

## Why it matters (vision link)

`VISION.md:27` — "no secrets in code" (by extension, no live secrets in API responses) — and `VISION.md:31` lists "secrets" as a security lens. `VISION.md:8` makes JWT + AES-256-GCM the security boundary: returning provider credentials to every authenticated caller defeats the provider-level authorization boundary. Because #209 deliberately scoped itself to GET, without this companion issue the leak remains reachable by simply re-POSTing/re-PUTting a provider — the fix is incomplete.

## Suggested fix

API-layer fix (same frozen-core auth exception as #153/#209, not an app capability), one session:

1. Extend `_redact_provider` to also redact `headers_template` and `body_template` — redact both wholesale, or redact only header values whose name matches `(?i)(authoriz|api[-_]?key|token|secret|password|credential)` and redact `body_template` wholesale (it is opaque and may embed any secret).
2. Apply it at **all four** echo sites (`:32`, `:44`, `:81`, `:123`). Redact a **copy** in the response only; never mutate the `record` before `register_provider`, so a sentinel echo cannot clobber stored config (preserve #153's `api_key` sentinel behavior).
3. Document the redaction in `api_service/api_documentation.md`, alongside #209.

Verify by observation through the API test client: POST a provider with a sentinel bearer token in `headers_template` and a sentinel key in `body_template`, then PUT an update to it — neither sentinel may appear in either write response, while non-secret fields stay visible and a subsequent chat still sends the real stored headers (redaction is response-only).

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.
