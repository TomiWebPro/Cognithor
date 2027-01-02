# Cognithor — API Documentation

## Overview

REST API for the Cognithor autonomous agent system. Built with FastAPI.

## Security Model (Three-Tier)

```
 Tier 1 — Public (plain HTTP)
   GET  /                        → server info
   GET  /health                  → health check
   GET  /onboarding/passkey      → onboarding passkey
   GET  /onboarding/passkey.qr   → onboarding QR image

 Tier 2 — Login (plain HTTP, credentials in body)
   POST /token                   → username + password → JWT

 Tier 3 — Encrypted (AES-256-GCM, key derived from JWT)
   All other endpoints           → request/response payloads encrypted
                                    key = SHA-256(JWT)
                                    JWT in Authorization: Bearer header
```

## Encryption Detail

Once a JWT is obtained, all authenticated API communication uses payload-level encryption:

- **Algorithm**: AES-256-GCM
- **Key derivation**: `SHA-256(JWT)` → 32 bytes (256 bits)
- **IV**: 12 random bytes, generated per-request
- **Tag**: 128-bit GCM authentication tag (included in ciphertext)
- **AAD**: none

**Request format** (client → server):
```json
{
  "iv": "base64-encoded 12-byte IV",
  "data": "base64-encoded ciphertext + auth tag"
}
```

**Response format** (server → client):
```json
{
  "iv": "base64-encoded 12-byte IV",
  "data": "base64-encoded ciphertext + auth tag"
}
```

The plaintext inside the envelope is the original JSON body. The middleware (`api_service/middleware.py`) transparently encrypts/decrypts — route handlers never see encrypted data. The JWT is read from the `Authorization: Bearer` header (not from inside the encrypted payload).

## Excluded Routes (No Encryption)

All routes under these prefixes bypass encryption:

| Prefix | Reason |
|---|---|
| `/` | Public server info |
| `/health` | Public health check |
| `/token` | Login — credentials sent in plaintext, JWT returned |
| `/onboarding` | Onboarding passkey + QR (public) |
| `/docs` | OpenAPI documentation |
| `/redoc` | OpenAPI documentation |
| `/openapi.json` | OpenAPI schema |

## Base URL

Defaults to `http://0.0.0.0:4464`. Configurable via `api_host` and `api_port` in the `api_config` database table.

## Authentication

### Obtaining a Token

```
POST /token
Content-Type: application/json

{"username": "admin", "password": "admin"}
```

**Response:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer"
}
```

### Token Expiry

- **Range**: 30 seconds (0.5 min) to 10 minutes
- **Default**: 10 minutes
- **Configurable via**: `PUT /settings/security` with `access_token_expire_minutes`

Once expired, the backend returns 401. The client must re-authenticate.

### Single-Session Enforcement

Only one active session per user. Each successful `POST /token` increments a `token_version` counter in the database for that user. The version is embedded in the JWT as the `ver` claim.

Every authenticated request (via `get_current_user`) compares the JWT's `ver` against the DB. If they differ, the backend returns `401 Token superseded by another login`.

```
Alice logs in  → token_version=2, JWT has ver=2
Bob logs in    → token_version=3, JWT has ver=3
Alice's next request → ver=2 != 3 → 401, connection dropped
```

The frontend health monitor detects the 401 and transitions to the reconnect screen automatically.

### Token Refresh

```
POST /settings/token/refresh
Authorization: Bearer <current_token>
```

Returns a new JWT with a fresh expiry **and the same token version** (no increment — same session).

## Onboarding Passkey

The passkey endpoint provides initial connection credentials to avoid the chicken-and-egg problem (needing credentials to get credentials).

```
GET /onboarding/passkey
```

**Response:**
```json
{
  "passkey": "<base64-encoded JSON>",
  "qr_code": "<base64-encoded PNG>"
}
```

The decoded passkey contains:
```json
{
  "host": "0.0.0.0",
  "port": 8000,
  "username": "admin",
  "password": "admin",
  "encryption_available": true
}
```

The frontend uses these credentials to call `POST /token`, then derives the encryption key from the returned JWT.

## API Endpoints

### Root

```
GET /
```

No auth. Returns server identity.

```json
{
  "message": "Cognithor API",
  "status": "running",
  "version": "0.1.0",
  "timestamp": "2026-05-22T22:00:00Z"
}
```

### Health Check

```
GET /health
```

No auth. Returns operational status.

```json
{
  "status": "healthy",
  "timestamp": "2026-05-22T22:00:00Z",
  "version": "0.1.0"
}
```

### Current User

```
GET /users/me
Authorization: Bearer <jwt>
```

Returns authenticated username. Encrypted response.

### Providers

All provider endpoints require authentication and use encrypted payloads.
Reads (`GET`) require any valid JWT and redact secrets: `api_key` is always
redacted, `headers_template` values whose header name looks secret-bearing
(`authorization`, `api-key`, `token`, `secret`, `password`, `credential`) are
redacted, and `body_template` is redacted wholesale (it may embed any
secret). Redaction is response-only — stored config keeps the live values so
chat keeps working. Error strings on the test routes are likewise scrubbed of
embedded URL credentials (sensitive query-string values). The test routes are
read-only health probes: they never rewrite routing state. Provider
mutations — `POST`/`PUT`/`DELETE` (delete also drops the cached client) and
both `POST /providers/{name}/test*` routes — require the admin account
(`api_users.is_admin`, the seeded `admin` operator); ordinary users receive
`403`. This prevents a low-privilege JWT from repointing the gateway and
replaying a stored key.

| Method | Path | Description |
|---|---|---|
| `GET` | `/providers` | List all providers |
| `GET` | `/providers/{name}` | Get provider by name |
| `POST` | `/providers` | Create provider |
| `PUT` | `/providers/{name}` | Update provider |
| `DELETE` | `/providers/{name}` | Delete provider |
| `POST` | `/providers/{name}/test` | Test provider connectivity (or specific model if `model` in body) |
| `POST` | `/providers/{name}/test-model/{model}` | Test a specific model by name |
| `GET` | `/providers/{name}/catalog` | What the provider offers right now (admin) |
| `POST` | `/providers/{name}/models` | Add and remove models, `{"add": [...], "remove": [...]}` (admin) |
| `GET` | `/local-services` | Programs for models, pictures, voices and more that answer on this computer (admin) |
| `POST` | `/local-services/{id}/connect` | Make a local service a provider, or add its new models to the one that already talks to it (admin) |
| `GET` | `/plans` | The subscriptions agents can use and how far each is set up (admin) |
| `POST` | `/plans/chatgpt/sign-in` | Open OpenAI's page to sign in on, `{"other_account": true}` for another account (admin) |
| `POST` | `/plans/chatgpt/sign-out` | End the sign-in (admin) |
| `POST` | `/plans/claude-code/connect` | Let agents answer through the installed Claude Code (admin) |

`catalog` asks live and keeps the answer for at most ten minutes. The list comes
from OpenRouter, the provider's own server or models.dev, whichever knows the
provider; `source` names it. Each model has `id`, `name`, `description`, `kind`
(`chat`, `image`, `video`, `audio`, `embedding`, `other`), `tier` (`flagship`,
`second`, `flash`, `flash-lite`, read from the name), prices in US dollars per
million tokens, `context`, `max_output`, `released`, `rank` (1 is the most used),
`free`, `open_weights`, `added` and `usable`. Agents can only use `chat` models.

`POST .../models` changes nothing but the lists it was given: the key, the
address and all other models stay as they are. Adding a model also stores its
prices, its context, and whether it refuses a temperature.

`local-services` asks the usual ports of this computer, never another one. Each
entry has `id`, `label`, `kind` (`chat`, `image`, `voice`, `search`, `memory`,
`code`, `automation`), `models`, `connectable` (its models can answer agents),
`provider` and `added` (the provider that talks to it and the models it has),
and `app` with `tasks` (what agents can have it do, and through which app).

`plans` tells for `chatgpt` whether it is `signed_in`, `allowed` to use the plan
and `waiting` for the browser, the `account`, the last `problem`, and the
`provider` agents choose it by. `sign-in` opens OpenAI's page in a browser on
the computer Cognithor runs on, because OpenAI sends the browser back to
`127.0.0.1`. It answers with `url`, `expires_in`, and `opened`, which is false
where there is no browser. Once signed in, the
provider `chatgpt` appears with the models of the account. No route returns a
token. For `claude_code` it tells whether the program is `installed` and
`signed_in`, and whether it is `on_plan` or bills an API key. Cognithor has no
sign-in for Claude: the user signs in in Claude Code itself.

### App sets

| Method | Path | Description |
|---|---|---|
| `GET` | `/app-groups` | Apps of one kind, listed as one entry: `id`, `name`, `description` and `apps` (each `app_id` with a few words on its use). Every app keeps its own id, settings and tabs |
| `GET` | `/app-sets` | Groups of apps to install together, each with `id`, `name`, `description` and `app_ids` |
| `POST` | `/agents/{agent_id}/app-sets/{set_id}` | Install the apps of a set that the agent lacks |

The answer to `POST` lists `installed`, `already_installed` and `unavailable`.
Apps the agent already has keep their settings, also when they are switched off.

### Agents

All agent endpoints require authentication and use encrypted payloads. Each agent is identified by a unique 6-character alphanumeric ID (`agent_id`). Models are linked via `model_ref` in the format `provider::model_name` (e.g. `openai::gpt-6.2-sol`).

Agents are owned by the JWT user that created them (`agents.owner`). Every
per-agent route — agents, notes, diary, alarms, apps and tab persistence —
returns the same `404` for a foreign agent as for an unknown one, so another
account cannot read the agent's rebuilt context or inject memory. The admin
operator keeps access to every agent, including legacy rows created before
ownership existed. `GET /agents` and `GET /agents/runtime` list only the
caller's agents (admin: all).

| Method | Path | Description |
|---|---|---|
| `GET` | `/agents` | List all agents |
| `GET` | `/agents/{agent_id}` | Get agent by 6-char ID |
| `POST` | `/agents` | Create agent |
| `PUT` | `/agents/{agent_id}` | Update agent (context window, model refs, name, toggles) |
| `DELETE` | `/agents/{agent_id}` | Delete agent |
| `POST` | `/agents/{agent_id}/runs` | Run a bounded agent goal (multi-turn tool loop) |
| `GET` | `/agents/{agent_id}/runs/{run_id}` | Get a run record |
| `POST` | `/agents/{agent_id}/runs/{run_id}/cancel` | Request cancellation of a running run |
| `POST` | `/agents/{agent_id}/plain-words` | Put thoughts into plain words with a light model |

**Create agent:**
```json
{
  "name": "MyAgent",
  "context_window": 8192,
  "model_ref": "openai::gpt-6.2-sol",
  "backup_model_ref": "anthropic::claude-sonnet-5-6",
  "show_notes": true,
  "show_diary": true
}
```

**Response:**
```json
{
  "id": 1,
  "agent_id": "aB3xK9",
  "name": "MyAgent",
  "context_window": 8192,
  "model_ref": "openai::gpt-6.2-sol",
  "backup_model_ref": "anthropic::claude-sonnet-5-6",
  "show_notes": true,
  "show_diary": true,
  "created_at": "...",
  "updated_at": "..."
}
```

### Agent fields

| Field | Type | Default | Description |
|---|---|---|---|
| `name` | string | required | Friendly agent name |
| `context_window` | int | 1000000 | Max token limit for context |
| `model_ref` | string | null | Primary model in `provider::model` format |
| `backup_model_ref` | string | null | Fallback model |
| `max_past_actions` | int | 15 | Number of past actions in context (min 3) |
| `agent_can_change_max_past_actions` | bool | false | Whether agent can self-adjust past action limit |
| `show_context_window` | bool | true | Show token usage tab |
| `show_notes` | bool | true | Show Notes tab (temporal memory, overwritable, auto-expires) |
| `show_diary` | bool | true | Show Diary tab (long-term memory, append-only) |
| `show_time` | bool | true | Show Time tab (simulated clock, alarm commands, pending alarms) |
| `status` | string | "active" | Agent status: `"active"` = running, `"idle"` = sleeping (woken by scheduler) |

### Plain words

`POST /agents/{agent_id}/plain-words` turns up to 8 passages of an agent's thinking
into one plain sentence each, plus 2 to 5 short steps when a passage describes a
sequence. The frontend's Orbit view uses it when its user switches it on. It spends
tokens on the provider (counted for the agent) and reads or changes none of the
agent's memory.

```json
{"texts": ["..."], "language": "zh", "model": null}
```

```json
{"model": "openrouter::google/gemini-3-flash", "items": [{"line": "...", "steps": []}]}
```

`language` is `en`, `zh`, `de` or `ja`. Without `model` the server picks a light model
from the agent's own provider (`endpoint/light_model.py`): by words in its name, then
by price. When there is none, the answer is `{"model": null, "items": []}`.

### Agent runs

`POST /agents/{agent_id}/runs` is the production execution entrypoint. It
persists the goal as a `user` past action, then drives the existing
`AgentRunner` turn loop: build context from the live tabs → call the agent's
provider → execute brace-parsed commands/apps → rebuild context → repeat until
the model returns a turn with no commands (final answer), a limit is reached,
or the run is cancelled.

**Request:**
```json
{
  "goal": "Read data/report.csv and write a summary note.",
  "system_prompt": "",
  "max_turns": 6,
  "temperature": 0.7,
  "max_tokens": null,
  "timeout_seconds": 120
}
```

| Field | Type | Default | Description |
|---|---|---|---|
| `goal` | string | required | User goal, capped at 4000 chars and persisted as a `user` past action |
| `system_prompt` | string | `""` | Optional extra instructions, capped at 2000 chars |
| `max_turns` | int | 6 | Model turns, clamped to 1–12 |
| `temperature` | number | 0.7 | Clamped to 0.0–2.0 |
| `max_tokens` | int/null | null | Per-call output cap, clamped to 1–8192 |
| `timeout_seconds` | number | 120 | Wall-clock cap checked between turns, clamped to 1–300 |

**Response** (same shape from `GET /agents/{agent_id}/runs/{run_id}`):
```json
{
  "run_id": "9f1c...",
  "agent_id": "aB3xK9",
  "goal": "Read data/report.csv and write a summary note.",
  "status": "completed",
  "cancel_requested": false,
  "error": null,
  "created_at": "...",
  "updated_at": "...",
  "turn_count": 2,
  "final_response": "Done — summary written.",
  "turns": [
    {"response": "", "command_results": [{"command": "execute", "data": {...}}]}
  ],
  "usage": {"input_tokens": 0, "output_tokens": 0, "cost": 0.0, "model": "gpt-6.2-sol"},
  "elapsed_seconds": 3.4
}
```

`status` is one of `completed`, `max_turns`, `timeout`, `budget`, `cancelled`
or `failed`. The call is synchronous: the blocking provider/app work runs in a
worker thread, so the API event loop stays responsive. A paused agent returns
`409`; an unknown agent or run returns `404`; a missing `goal` returns `422`.

**Frontend example (plaintext; the encryption middleware encrypts bodies
automatically once the JWT is attached):**
```js
const res = await fetch(`/agents/${agentId}/runs`, {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    "Authorization": `Bearer ${jwt}`,
  },
  body: JSON.stringify({ goal: "Summarize today's diary.", max_turns: 4 }),
});
const run = await res.json();
console.log(run.run_id, run.status, run.final_response);
```

### Notes

| Method | Path | Description |
|---|---|---|
| `GET` | `/agents/{agent_id}/notes` | Get current note content |
| `PUT` | `/agents/{agent_id}/notes` | Overwrite note content |

**Read notes:**
```json
GET /agents/{agent_id}/notes

Response:
{
  "agent_id": "aB3xK9",
  "notes": "current plan here"
}
```

**Write notes:**
```json
PUT /agents/{agent_id}/notes
{
  "content": "new plan here"
}

Response:
{
  "agent_id": "aB3xK9",
  "notes": "new plan here"
}
```

### Diary

| Method | Path | Description |
|---|---|---|
| `POST` | `/agents/{agent_id}/diary` | Append to today's diary entry |
| `GET` | `/agents/{agent_id}/diary` | List diary entries (optional `?date=YYYY-MM-DD`) |

**Append to diary:**
```json
POST /agents/{agent_id}/diary
{
  "content": "Accomplished X, Y, Z"
}

Response:
{
  "success": true,
  "date": "2026-06-08",
  "type": "diary"
}
```

**List diary entries:**
```json
GET /agents/{agent_id}/diary

Response:
{
  "agent_id": "aB3xK9",
  "entries": [
    {
      "date": "2026-06-08",
      "content": "Accomplished X, Y, Z",
      "created_at": "...",
      "updated_at": "..."
    }
  ]
}
```

### Alarms

| Method | Path | Description |
|---|---|---|
| `GET` | `/agents/{agent_id}/alarms` | List all alarms for an agent |
| `POST` | `/agents/{agent_id}/alarms` | Create a new alarm |
| `DELETE` | `/alarms/{alarm_id}` | Cancel a non-triggered alarm |

**Create alarm:**
```json
POST /agents/{agent_id}/alarms
{
  "time": "2026-06-09T10:00:00+00:00",
  "time_type": "agent",
  "message": "check inventory"
}

Response:
{
  "agent_id": "aB3xK9",
  "alarm_id": "m61amau0",
  "time": "2026-06-09T10:00:00+00:00",
  "message": "check inventory"
}
```

`time_type` can be `"agent"` (default, compared against simulated clock) or `"real"` (converted to agent time via ratio).

**List alarms:**
```json
GET /agents/{agent_id}/alarms

Response:
{
  "agent_id": "aB3xK9",
  "alarms": [
    {
      "id": "m61amau0",
      "agent_id": "aB3xK9",
      "alarm_time": "2026-06-09T10:00:00.123456+00:00",
      "time_type": "agent",
      "message": "check inventory",
      "triggered": false,
      "created_at": "2026-06-09T08:00:00"
    }
  ]
}
```

**Cancel alarm:**
```json
DELETE /alarms/m61amau0

Response:
{
  "alarm_id": "m61amau0",
  "status": "cancelled"
}
```

Returns 404 if alarm is already triggered or does not exist.

### Settings

All settings endpoints require authentication and use encrypted payloads.

| Method | Path | Description |
|---|---|---|
| `GET` | `/settings` | Get all settings |
| `PUT` | `/settings` | Update settings |
| `GET` | `/settings/users` | List users |
| `POST` | `/settings/users` | Create user |
| `PUT` | `/settings/users/me/password` | Change own password |

### Security Settings

| Method | Path | Description |
|---|---|---|
| `GET` | `/settings/security` | Get security config (TTL, DB encryption status, keyring status) |
| `PUT` | `/settings/security` | Update security config — TTL (0.5–10 min) or toggle DB encryption |
| `POST` | `/settings/token/refresh` | Refresh JWT token (same session, version preserved) |

When toggling database encryption, all three databases (`cognithor.db`, `cognithor_logs.db`) are converted via SQLite `iterdump` + recreate. The operation sets `encryption_in_progress` to prevent concurrent toggles (409 if attempted).

### Settings (General)

| Method | Path | Description |
|---|---|---|
| `GET` | `/settings` | Get all config key-values |
| `PUT` | `/settings` | Update config key-value pairs |
| `GET` | `/settings/users` | List users and creation dates |
| `POST` | `/settings/users` | Create new user (ordinary user; only the seeded `admin` is `is_admin`) |
| `PUT` | `/settings/users/me/password` | Change own password (requires `old_password` + `new_password`) |

## Key Implementation Files

| File | Purpose |
|---|---|
| `api_service/encryption.py` | `derive_key()`, `encrypt_payload()`, `decrypt_payload()` |
| `api_service/middleware.py` | `EncryptionMiddleware` — transparent encryption/decryption |
| `api_service/auth.py` | JWT creation, validation, TTL (float, supports sub-minute), token version enforcement |
| `api_service/database.py` | `ApiConfigManager` — DB schema, user management, config storage, password hashing |
| `api_service/main.py` | FastAPI app entry point, CLI (`-i` for interactive menu, `--encrypt`/`--no-encrypt`), DB encryption auto-detect |
| `api_service/cli_launcher.py` | Interactive CLI menu — status, provider CRUD, model management, connection info + passkey generation |
| `api_service/routers/base.py` | Root (`GET /`) and health (`GET /health`) endpoints |
| `api_service/routers/auth_router.py` | Login (`POST /token`) and current user (`GET /users/me`) |
| `api_service/routers/providers_router.py` | Full provider CRUD + test endpoints |
| `api_service/routers/security_router.py` | TTL validation (0.5–10 min range), DB encryption toggle, token refresh |
| `api_service/routers/settings_router.py` | General settings CRUD, user management |
| `api_service/routers/onboarding_router.py` | Passkey + QR code generation for frontend onboarding |
| `api_service/routers/notes_router.py` | Notes CRUD (`GET/PUT /agents/{id}/notes`) |
| `api_service/routers/diary_router.py` | Diary append + list (`POST/GET /agents/{id}/diary`) |
| `api_service/routers/alarms_router.py` | Alarm CRUD (`GET/POST /agents/{id}/alarms`, `DELETE /alarms/{id}`) |
| `core/time/time_service.py` | Configurable simulated clock with epoch mapping and ratio |
| `core/time/time_handler.py` | `[Time]` system persistent tab — clock display, alarm commands |
| `core/time/alarm_service.py` | Alarm CRUD with agent/real time conversion, trigger detection |
| `core/time/scheduler.py` | Background daemon thread — polls alarms every 1s, wakes idle agents |

## Error Codes

| Code | Meaning |
|---|---|
| 200 | Success |
| 400 | Bad request (invalid TTL range, malformed encrypted payload, missing fields) |
| 401 | Unauthorized — `"Could not validate credentials"` (missing/invalid/expired JWT) |
| 401 | Unauthorized — `"Token superseded by another login"` (version mismatch) |
| 403 | Forbidden — wrong current password on password change |
| 404 | Resource not found |
| 409 | Conflict (duplicate provider, duplicate user, encryption toggle already in progress) |
| 422 | Invalid input (missing required fields) |
| 500 | Server error |

## Quickstart

```bash
cd cognithor/
python onboarding/setup.py init --no-encrypt
python -m api_service.main              # starts uvicorn server
# or
python -m api_service.main -i           # interactive CLI menu (no server)

# Health check (public)
curl http://localhost:4464/health

# Login (plain)
curl -X POST http://localhost:4464/token \
  -H "Content-Type: application/json" \
  -d '{"username": "admin", "password": "admin"}'

# Authenticated request (encrypted)
# From the frontend — handles encryption automatically
```

## Security Summary

| Aspect | Status |
|---|---|
| Public endpoints | Plain HTTP, no auth |
| Login | Plain HTTP, credentials in body |
| Authenticated payloads | AES-256-GCM encrypted, key = SHA-256(JWT) |
| Key derivation | SHA-256 of the JWT (stateless, no storage) |
| Token TTL | 30s–10min (0.5–10), configurable in DB via `access_token_expire_minutes` |
| Token refresh | Available, keeps same token version |
| Single-session | Enforced via `ver` claim in JWT, incremented on each login |
| Onboarding passkey | Base64-encoded, carries host+credentials |
| DB encryption | Optional SQLCipher via `pysqlcipher3`/`sqlcipher3`, key from env var → keyring → fallback |
| Keyring | OS keyring (via `keyring` lib) stores DB encryption key |
| CLI | Interactive menu for provider CRUD, model testing, passkey generation |
| Password storage | bcrypt-hashed in `api_users` table |

## Seeing what agents did, and writing as yourself

- `GET /agents/{agent_id}/run-history?limit=` - past runs, newest first (goal, status, times, turn count, answer), alarm wakes included.
- `GET /agents/{agent_id}/runs/{run_id}/events` - after a restart, replays the events stored when the run finished, reasoning included.
- `GET /agents/{agent_id}/actions?limit=` - the stored past actions in full. The agent's own `max_past_actions` still bounds how many exist.
- `POST /player/apps/{app_id}/actions/{action}` - mail and chat under the human's own address, `player`. Same actions as the per-agent gateway. Sending does not wake the recipient; start a run for that.

## Connecting a frontend on another device

The server prints the address to type when it starts, and the onboarding passkey carries it (`host`, plus `hosts` when there are several). A frontend served to a browser from another origin needs `COGNITHOR_CORS_ORIGINS`, a comma-separated list; it is off by default.

