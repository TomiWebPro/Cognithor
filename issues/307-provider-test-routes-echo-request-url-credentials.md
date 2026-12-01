# [P1] Provider test routes return raw exception strings that echo full request URLs (and embedded credentials) to any JWT holder

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/routers/providers_router.py:151-156` — `POST /providers/{name}/test` returns `str(e)` on generic exception
  - `api_service/routers/providers_router.py:158-174` — the `check_status` branch returns `status_result.error` / `str(e)`
  - `api_service/routers/providers_router.py:187-193` — `POST /providers/{name}/test-model/{model}` returns `str(e)`
  - `endpoint/providers.py:144-160` — `url = self.record.endpoint_path` is used verbatim and `resp.raise_for_status()` is called
  - `endpoint/providers.py:168-172` — the full URL is interpolated into the error log
  - `endpoint/providers.py:259-262`, `:311-315` — `RuntimeError` messages embed `self._request_target(endpoint_path)`

## Problem

All three provider test routes are gated only by `Depends(get_current_user)` (result bound to `_`), and all three hand raw exception text straight back to the caller:

```python
# providers_router.py:155-156 (and identical at :167-174, :192-193)
except Exception as e:
    return {"provider": name, "model": model_name, "available": False,
            "latency_ms": None, "error": str(e), "last_checked": None}
```

`endpoint_path` is free-form (`url = self.record.endpoint_path`, `providers.py:145`) and is commonly written with a credential in the query string, e.g. `https://host/v1/chat?api_key=...`. `HttpProvider.chat()` calls `resp.raise_for_status()` (`providers.py:160`); `httpx.HTTPStatusError.__str__` includes the **complete request URL**. Verified on this checkout:

```
str(HTTPStatusError from https://example.com/v1/chat?api_key=SUPERSECRET123)
 -> "Client error '401 Unauthorized' for url 'https://example.com/v1/chat?api_key=SUPERSECRET123' ..."
```

So any holder of a valid JWT can call a test route against a provider whose endpoint URL embeds a key and read that key back verbatim in the `error` field. The same full URL is interpolated into `RuntimeError` messages (`providers.py:259-262`, `:311-315`) and persisted into the log DB (`providers.py:168-171`).

This gap is explicitly left open by the backlog: #282 states verbatim *"test_provider error paths (`:156`, `:168-174`) surface raw exception strings from the provider, which is a separate concern and not the subject of this issue."* #209 and #282 redact *stored* template fields in GET/POST/PUT responses but do not touch error echoes; #286 is about test routes mutating routing state, not what they return. No open issue names the error-string disclosure.

## Why it matters (vision link)

VISION.md:27 "no secrets in code" (by extension, no live secrets in API responses/logs) and VISION.md:31, which names "secrets" as a security lens. VISION.md:8 makes JWT + AES-256-GCM the security boundary; returning a provider's embedded credential to every authenticated caller — not just the provider owner — defeats the provider-level authorization boundary and lets a low-privilege user act as that provider.

## Suggested fix

API-layer fix (same unavoidable frozen-core auth exception as #153/#209/#282), one session:

1. Add one shared sanitizer for provider error strings: redact query-string values whose key matches `(?i)(api[-_]?key|token|key|secret|password|auth)` and never include the full URL in `RuntimeError` messages (log a redacted host/path form instead).
2. Apply it at all three echo sites in `providers_router.py` (`:156`, `:172`, `:193`) and at the `RuntimeError` constructions in `endpoint/providers.py` (`:259`, `:311`). Keep redaction response/log-only; do not mutate stored provider config.
3. Document the behavior in `api_service/api_documentation.md` alongside #209/#282.

Observe with the API test client: register a provider whose `endpoint_path` carries a sentinel `?api_key=SENTINEL`, force a non-2xx response, call all three test routes as a JWT holder and read the output — the sentinel must not appear in any `error` field or log line, while non-secret fields and provider status remain visible. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

