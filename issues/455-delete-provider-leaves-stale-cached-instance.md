# [P1] `DELETE /providers/{name}` leaves a cached `HttpProvider` alive — revoked providers keep serving with their API key

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `api_service/routers/providers_router.py:127-134` — the delete route calls `endpoint_mgr.tracker.delete_provider(name)` directly
  - `endpoint/manager.py:41-47` — `_get_provider_instance()` caches by name; a cache hit never re-reads the tracker, so deletion is invisible
  - `endpoint/manager.py:49-52` — `_drop_provider_instance()` is the only cache invalidation (also closes the pooled client)
  - `endpoint/manager.py:238-247` — `EndpointManager.delete_provider()` correctly does both, but no route calls it
  - `endpoint/manager.py:79` — `chat()` sends turns through `_get_provider_instance(provider)` by name
  - `endpoint/providers.py:103-105,144-152` — the cached instance keeps `record.api_key` and attaches `Authorization: Bearer <key>` from it on every chat
  - `core/agent/runner.py:168-182` — agent turns pass the model-ref provider name straight into `endpoint_mgr.chat()`
  - Distinct from #339 (P0: `PUT /providers/{name}` repoints a preserved key to a new destination), #286 (provider *test* routes persist routing state), #183 (unvalidated absolute `endpoint_path` at request time), #307 (error-string credential echo) and done #039 (client reuse for performance).

## Problem

"Delete provider" removes the DB row but not the live object. The route bypasses the
manager method that was written for exactly this purpose:

```python
# api_service/routers/providers_router.py:132-134
if not endpoint_mgr.tracker.delete_provider(name):
    raise HTTPException(status_code=404, detail="Provider not found")
return {"deleted": True}

# endpoint/manager.py:238-242 — the path the route should have used
if not self.tracker.delete_provider(name):
    return False
self._drop_provider_instance(name)
```

Verified on this checkout with the real `EndpointManager` and an in-memory fake
tracker (no files or DB touched):

```
inst = m._get_provider_instance('revoked')   # caches record with api_key=SECRET,
                                             #   base_url=https://old.example
tracker.delete_provider('revoked')           # exactly what the REST route does
'revoked' in m._instances                    -> True
m._instances['revoked'].record.api_key       -> 'SECRET'
m._instances['revoked'].record.base_url      -> 'https://old.example'
m.delete_provider('revoked')                 -> drops the cached instance correctly
```

After the delete, `GET /providers` no longer lists the provider, but any agent whose
`model_ref` still names it (`runner.py:168-170`) keeps getting the cached instance and
sends its entire rebuilt prompt plus the preserved bearer key to the old destination
— indefinitely, until process restart. The deletion therefore does not revoke either
the credential or the destination, and the UI/API gives no hint that traffic is still
flowing. With open #214 (any JWT can use these routes) this is an incident-response
blind spot, not merely a stale-cache annoyance.

## Why it matters (vision link)

VISION.md:8 lists JWT + AES-256-GCM + optional SQLCipher as the security model and
VISION.md:26-27 requires "Safe by default ... no secrets in code"; VISION.md:31 names
"secrets" in the auditor's security lens. A revoke action that leaves a live bearer
credential in the request path breaks that promise. The same stale object is also
invisible in the tab-world (VISION.md:22-23): neither a human in the simulator nor
the agent seeing `__past_actions__` can observe that a "deleted" provider is still
serving turns.

## Suggested fix

One-session fix by the fix department (no new core logic): change
`api_service/routers/providers_router.py:132` to call
`endpoint_mgr.delete_provider(name)` instead of `endpoint_mgr.tracker.delete_provider(name)`;
that helper already removes and closes the cached client and logs the deletion. Add a
lifecycle smoke that deletes a provider which has just served a chat and then observes
the next agent turn (via `tests/sim_observe.py` semantics or the API) falling back or
failing closed — not silently reusing the cached key. Keep the existing 404 behaviour
for an unknown name.

## Builder notes
Batch-A (0659bbe/23da763, merged e412e46): fix + regression test (tests/test_batch_a_auth_hardening_fix.py or flipped baseline). Targeted 113 green.

