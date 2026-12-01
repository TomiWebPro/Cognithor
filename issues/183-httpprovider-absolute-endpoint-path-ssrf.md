# [P1] LLM gateway `HttpProvider` connects to an unvalidated absolute `endpoint_path` — provider-test API is an SSRF proxy

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `endpoint/providers.py:144-159` (`url = self.record.endpoint_path`; `client.stream("POST", url, ...)`)
  - `endpoint/providers.py:207-211` (`_build_client` sets only `base_url` + timeouts; no destination policy)
  - `endpoint/models.py:13-18` (`ProviderRecord.endpoint_path` is a free-form `str`)
  - `endpoint/manager.py:167-193,195-225` (`test_model` / `check_status` call `HttpProvider.chat`)
  - `endpoint/manager.py:230` (`register_provider` stores the record without validation)
  - `api_service/routers/providers_router.py:47-81` (`POST /providers` accepts arbitrary `base_url`/`endpoint_path`/`headers_template`/`body_template`)
  - `api_service/routers/providers_router.py:84-123,137-174` (`PUT`, `POST /providers/{name}/test` reach the sink)

## Problem

The universal gateway builds the request URL straight from a stored
`endpoint_path` string. With httpx, an **absolute** URL passed to
`client.stream` overrides the client's `base_url` entirely:

```python
# endpoint/providers.py:144-159
client = self._get_client()
url = self.record.endpoint_path
headers = dict(self.record.headers_template)
headers["Content-Type"] = "application/json"
if self.record.auth_type == "bearer":
    headers["Authorization"] = f"Bearer {self.record.api_key}"
...
with client.stream("POST", url, json=body, headers=headers) as resp:
```

No code anywhere in `endpoint/` resolves or checks the destination. The create
and update routes accept any string for `endpoint_path`, `base_url`,
`body_template` and `headers_template`, and the authenticated test routes call
the same `chat()` sink, so an operator (or anyone with a JWT) can turn the
provider test into an outbound request to an internal host with an
attacker-chosen body and headers:

```
POST /providers  {"name":"x","base_url":"https://example.com",
                  "endpoint_path":"http://169.254.169.254/latest/meta-data/",
                  "body_template":"{}", ...}
POST /providers/x/test   -> EndpointManager.check_status -> HttpProvider.chat
                         -> httpx POST to 169.254.169.254
```

Verified with this box's httpx (no network call made):

```
httpx.Client(base_url="https://api.openai.com")
  .build_request("POST", "http://169.254.169.254/latest/meta-data/").url
  -> URL('http://169.254.169.254/latest/meta-data/')
```

This is a blind SSRF (response content is parsed as an LLM completion, but the
request — with configured auth headers — is sent, and errors/usage can leak
through the test response). The same sink serves production chat, so any
provider record reachable through the config/DB layer is affected.

## Why it matters (vision link)

VISION.md:26-27 requires "safe by default: … network calls capped, no secrets in
code" and VISION.md:31 lists unsafe network fetch as a first-class audit area.
`endpoint/` is a frozen core component and the one universal gateway for every
vendor; an unchecked absolute URL there bypasses all of the app-level
destination guards the vision relies on. #088/#174 closed this class for
`fetch_url` and three net apps, but the gateway itself was never in scope.

## Suggested fix

Frozen-core security exception (like #108/#135/#153/#168), core-unavoidable:

1. In `HttpProvider.chat()` (or `_build_client`), parse `url` and reject
   absolute `endpoint_path` values unless the host is on an explicit,
   operator-controlled allowlist; require https by default and refuse
   plaintext http except for loopback development with an explicit flag.
2. Resolve the destination once and pin the connection to validated public IPs
   — reuse the resolve-once/`_PinnedHTTPSConnection` pattern from `fetch_url`
   (#088) — rejecting private, loopback, link-local, reserved and multicast
   addresses. Re-pin on redirects. Keep `base_url` + `endpoint_path` joining
   deterministic so a relative path cannot be reinterpreted as absolute.
3. Validate `base_url`/`endpoint_path` in `providers_router.create_provider`
   and `update_provider` too, so a hostile record cannot be stored and later
   used by the chat path. Keep timeouts and response-size caps unchanged.
4. Observe via the API/provider test: a normal https provider still tests OK;
   a provider targeting `127.0.0.1`/`169.254.169.254`, or carrying an absolute
   `endpoint_path`, is rejected with an observable policy error and **no**
   request is sent.

Distinct from #010 (unbounded response *read* size) and #039 (client reuse):
both assume a legitimate destination. Distinct from #054/#088/#174 and
#100/#135/#171, which name apps or a model-chosen `base_url` in `http_api`, not
the `endpoint/` gateway's `endpoint_path` sink.

## Builder notes
Batch-C (2519dec, merged dd478df): absolute endpoint_path rejected with observable policy error, no request sent. Regression test in tests/test_api_provider_absolute_endpoint_ssrf_baseline.py.
