# [P1] Provider "test" routes persist availability into the production routing table

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `api_service/routers/providers_router.py:137-156` (`POST /providers/{name}/test`) and `:177-193` (`POST /providers/{name}/test-model/{model}`) — both call `endpoint_mgr.test_model` and are guarded only by `Depends(get_current_user)`
  - `endpoint/manager.py:195-225` — `:211` `passed = usage.output_tokens == 1`; `:218-221` writes `record.active_models[model_name]`, `record.is_active` and `self.tracker.save_provider(record)`; `:222` drops the cached instance
  - `endpoint/database.py:305-324` — `get_active_provider()` selects a provider when **any** `active_models` value is `1`, otherwise falls back to `is_active = 1`
  - `issues/183-httpprovider-absolute-endpoint-path-ssrf.md:10,35-38` (names `test_model` only as an SSRF sink), `issues/282-provider-write-routes-echo-template-credentials.md:40` (explicitly scopes test error paths out), `issues/209-provider-templates-leak-credentials-in-get-routes.md` (GET-only redaction)

## Problem

`EndpointManager.test_model` is documented/behaved as a health check, but it writes the result into the shared state that production chat uses to choose a provider:

```python
# endpoint/manager.py:211-222
passed = usage.output_tokens == 1
result = {"available": passed, ...}
record.active_models[model_name] = result["available"]
any_active = any(record.active_models.values())
record.is_active = any_active
self.tracker.save_provider(record)
self._drop_provider_instance(name)
```

`get_active_provider()` (`endpoint/database.py:311-324`) reads exactly those fields on every agent chat call. So a route named "test" silently rewrites global routing state, with no confirmation and no separation between test and production state. Both routes are reachable by any JWT holder (`providers_router.py:142`, `:182`).

Two concrete consequences:

- **Deactivation:** test a model whose response does not yield exactly one output token → `available=False` is persisted; if it was the provider's only active model, `is_active` becomes false and `get_active_provider()` switches to another provider (or none). All agents' chat traffic is rerouted.
- **Activation / credential steering:** combined with the unvalidated absolute `endpoint_path` of #183, point a provider at an attacker endpoint that returns a one-token completion; the test marks it active, `get_active_provider()` can then select it, and every agent's prompt plus the configured `api_key`/`headers_template` is sent there.

This is not already filed. #183 (open) treats `test_model` purely as an SSRF sink and never mentions that it *persists* `active_models`/`is_active`; fixing #183's URL validation would not stop the deactivation path. #282's builder-facing note at `:40` explicitly calls test error paths "a separate concern". #209 redacts credentials on GET routes only. #214 is about missing JWT→agent ownership, not global gateway config. No issue states that a "test" endpoint changes which provider serves every agent.

## Why it matters (vision link)

`VISION.md:26-27` requires "confirmations honored" and safe defaults; `VISION.md:31` lists security as a first-class lens; `VISION.md:8` and `agent.md:22` make the single universal gateway (with per-agent `provider::model` refs and health/usage stats) the trust boundary. A read-only-sounding test call that mutates that boundary for all agents violates the confirmation rule and lets one authenticated caller reroute the entire agent fleet.

## Suggested fix

`endpoint/` and `api_service/` are frozen (`VISION.md:13-15`), so this is an unavoidable frozen-layer change — flag the exception. One session:

1. Make `test_model` / `check_status` compute availability without writing: pass a `persist=False` flag or operate on a copy of `ProviderRecord`; leave `save_provider`, `is_active` and `_drop_provider_instance` to the explicit `PUT /providers` path (or require `persist=true` plus an admin check in `providers_router.py`).
2. Keep the reported `available`/`latency_ms`/`error` fields unchanged so the test UI still works.
3. Observe with a TestClient + temp provider DB: call test-model against a deliberately bad provider, then read `GET /providers` and `get_active_provider()` before and after — routing must be unchanged while `available:false` is still reported. Repeat with a healthy provider and confirm the explicit update route still activates it.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

