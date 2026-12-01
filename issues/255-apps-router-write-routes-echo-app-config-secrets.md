# [P1] `enable`/`disable`/`set_config` write routes echo raw app config — bearer tokens leak past the #252 redaction sweep

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/routers/apps_router.py:231-241` — `enable_app` returns `vars(record)`
  - `api_service/routers/apps_router.py:244-254` — `disable_app` returns `vars(record)`
  - `api_service/routers/apps_router.py:257-271` — `set_app_config` returns `vars(record)`
  - `apps_service/database.py:376-388, 390-402, 442-454` — all three return the full `AgentAppRecord` via `get_agent_app`
  - `apps_service/models.py:51-58` — `AgentAppRecord.config` is a raw `Optional[str]`, no redaction
  - `apps/http_api/manifest.py:100-107` — config `headers` documented as `{"Authorization": "Bearer ..."}`
  - `apps/notify/manifest.py:63-69` — config `api_key` is `type: password`, "bearer token sent as Authorization header"
  - Contrast: open `issues/252-apps-router-get-routes-leak-app-config-secrets.md` — scopes its fix to the four GET/install echo sites (`:161`, `:171`, `:202`, `:215`) only

## Problem

The three per-agent app **write** routes serialize the full database record with
`vars()`, which includes the unredacted config JSON string:

```python
# api_service/routers/apps_router.py:238-241
record = agent_app_mgr.enable_app(agent_id, app_id)
if record is None:
    raise HTTPException(status_code=404, detail="App installation not found")
return vars(record)          # includes `config` verbatim
```

`disable_app` (`:251-254`) and `set_app_config` (`:268-271`) do the same. Both
`enable_app` and `disable_app` modify only `is_enabled` and still return the
stored config, so a caller never needs to issue a GET to read it. `http_api`'s
`headers` config is documented as carrying `Authorization: Bearer ...`, and
`notify`'s `api_key` is declared `type: password` — both are stored verbatim by
`set_app_config` and sent as live credentials on outbound calls.

These routes bind `get_current_user` to `_` and do no ownership check (open #214),
so any holder of a valid JWT can call
`PUT /agents/<victim>/apps/http_api/enable` and read the victim's live bearer
token from the response. `#252` names exactly four echo sites and its suggested
fix says "Apply the same helper at **all four** echo sites"; a builder
implementing it as scoped leaves these three endpoints leaking the same
secrets. `#153` redacts only global settings keys and `#209` only provider
templates — neither touches `agent_apps.config`.

## Why it matters (vision link)

`VISION.md:8` makes JWT + AES-256-GCM the security boundary; echoing stored
third-party bearer tokens to every authenticated caller defeats it and lets a
low-privilege user act as a configured provider or webhook sender.
`VISION.md:27` — "no secrets in code" extends to no live secrets in routine API
responses — and `VISION.md:31` lists "secrets" as a first-class security lens.
`VISION.md:22-23` requires a faithful, safe agent world, which a credential-theft
surface behind a one-field `enable` toggle is not.

## Suggested fix

API-layer fix (same frozen-core auth exception already used by #153/#198/#209/#252).
One session:

1. Factor the response redaction into one shared helper in
   `api_service/routers/apps_router.py` (e.g. `_redact_agent_app(record) -> dict`)
   that copies `vars(record)` and redacts `config`.
2. Apply it at **all seven** echo sites — the four from #252 (`:161`, `:171`,
   `:202`, `:215`) and the three write routes here (`:241`, `:254`, `:271`) — so
   list, enabled, install, detail, enable, disable and config-set cannot drift.
   Prefer redacting the whole `config` in responses; if benign config must stay
   visible, redact values whose keys match
   `(?i)(api[-_]?key|token|secret|password|authoriz|credential|headers)` and
   re-serialize the rest. Keep redaction response-only: a sentinel must never be
   written back by PUT (preserve #153's write semantics).
3. Document the redaction in `api_service/api_documentation.md`.
4. Verify by observation with the FastAPI test client: install `http_api` and
   `notify` with sentinel credentials, then call all three PUT routes plus the
   four GET routes as an authenticated user — no sentinel may appear in any
   response — and confirm a subsequent outbound call still sends the real
   stored credential.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.
