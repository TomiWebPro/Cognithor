# [P1] `GET /agents/{id}/apps*` returns raw app config — live http_api/notify bearer tokens to any JWT holder

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/routers/apps_router.py:154-161` — `list_agent_apps` returns `[vars(a) for a in apps]`
  - `api_service/routers/apps_router.py:164-171` — `list_enabled_agent_apps` returns `[vars(a) for a in apps]`
  - `api_service/routers/apps_router.py:192-202` — `install_app` echoes `vars(result)`
  - `api_service/routers/apps_router.py:205-215` — `get_agent_app` returns `vars(record)`
  - `apps_service/models.py:50-58` — `AgentAppRecord.config` is a raw `Optional[str]`, no redaction
  - `apps_service/database.py:442-455` — `set_app_config` stores the supplied `config` string verbatim
  - `apps/http_api/manifest.py:100-107` — config `headers` documented as `{"Authorization": "Bearer ..."}`
  - `apps/notify/manifest.py:63-69` — config `api_key` is `type: password`, "bearer token sent as Authorization header"
  - Contrast: `api_service/routers/providers_router.py:15-19` (`_redact_provider`), open #209, done #153

## Problem

Every app-installation GET route serializes the raw database record with `vars()`,
and `AgentAppRecord.config` is the unredacted JSON string of the app's config:

```python
# api_service/routers/apps_router.py:154-161, 164-171, 205-215
apps = agent_app_mgr.list_agent_apps(agent_id)
return [vars(a) for a in apps]                       # includes `config` verbatim
...
record = agent_app_mgr.get_agent_app(agent_id, app_id)
if record is None:
    raise HTTPException(status_code=404, detail="App installation not found")
return vars(record)                                   # includes `config` verbatim
```

```python
# apps_service/models.py:50-58
@dataclass
class AgentAppRecord:
    ...
    config: Optional[str] = None                       # raw JSON string
```

The config of two live apps is explicitly secret-bearing: `http_api`'s `headers`
field is documented as carrying `{"Authorization": "Bearer ..."}` and is merged
verbatim into every outbound call, and `notify`'s `api_key` is declared
`type: password` and sent as an Authorization header. Both are stored by
`set_app_config` unmodified and are therefore echoed by all four routes above to
**any** holder of a valid JWT (these routes bind `get_current_user` to `_` and do
no ownership check).

Observation: install `http_api` with
`config = {"headers": "{\"Authorization\": \"Bearer SENTINEL-TOKEN\"}"}`, then
`GET /agents/<id>/apps/http_api` — the response contains the literal
`SENTINEL-TOKEN`. The same holds for `notify`'s `api_key` and for the list/enabled
routes.

This is a distinct gap in the redaction sweep: #153 redacts only global settings
keys (`secret_key`, `encryption_key`, `frontend_password`) and #209 redacts
`headers_template` / `body_template` in `providers_router.py`. Neither touches
`agent_apps.config`. Fixing #214's missing JWT→agent ownership binding also does
not fix this: the owner of an agent is still returned its own live third-party
credentials in plaintext on every read, exactly as #209 describes for provider
templates.

## Why it matters (vision link)

`VISION.md:27` — "no secrets in code"; by extension no live secrets in API
responses. `VISION.md:31` lists "secrets" as a first-class security lens.
`VISION.md:8` makes JWT + AES-256-GCM the security boundary — returning stored
third-party bearer tokens to every authenticated caller defeats that boundary and
lets a low-privilege user act as a configured provider or webhook sender.
`VISION.md:22-23` also requires a faithful, human-observable agent world; a
credential-theft surface hidden behind a routine settings GET is not safe by
default (`VISION.md:26-27`).

## Suggested fix

API-layer fix (same frozen-core auth exception already used by #153/#198/#209 —
this is an auth/serialization surface, not an app capability). One session:

1. Add one shared helper in `api_service/routers/apps_router.py`, e.g.
   `_redact_agent_app(record) -> dict`: copy `vars(record)` and redact `config`.
   Prefer redacting the whole `config` string in all GET responses; if benign
   config must stay visible, parse the JSON and redact only values whose key
   matches `(?i)(api[-_]?key|token|secret|password|authoriz|credential|headers)`,
   re-serializing the rest.
2. Apply the same helper at **all four** echo sites (`:161`, `:171`, `:202`,
   `:215`) so list, enabled, install and detail cannot drift. Preserve #153's
   write semantics: a redacted sentinel must never be written back by PUT, i.e.
   redaction is response-only.
3. Document the redaction and the field pattern in
   `api_service/api_documentation.md`.
4. Verify by observation with the FastAPI test client: install `http_api` and
   `notify` with sentinel credentials, read both GET routes and the install
   response as an authenticated user — no sentinel may appear; a subsequent
   outbound call must still send the real stored credential.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

