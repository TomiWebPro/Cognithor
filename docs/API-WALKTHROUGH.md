# Driving the API by hand (verified walkthrough)

This page is the scripted counterpart to the README quickstart: how to go from
a running server to a completed agent run with `curl` / a few lines of Python,
and how to read the responses. Every command here was executed against a
throwaway deployment (isolated `HOME`, `COGNITHOR_DATA_DIR`,
`COGNITHOR_BOOTSTRAP_FILE`, own port) on 2026-12-22; the numbers quoted are
from that run.

If you only want to *use* Cognithor interactively, the console (`-i`) and the
simulator (`-s`) are the friendlier paths - see
[TUI-ONBOARDING-GUIDE.md](TUI-ONBOARDING-GUIDE.md). This page is for scripting
and for agents that drive the API.

## 1. Log in

The one-time credential file written by `init` has two `key=value` lines
(`username=...`, `password=...`) - read the password from there. The password
is random and may contain quotes or control characters, so never paste it
into a hand-written JSON string; build the request with `jq` or Python:

```bash
# the file is two lines: username=admin and password=<value>
# send only the value after password=, never the whole file:
PW=$(grep '^password=' ~/.config/cognithor/bootstrap-admin-password | cut -d= -f2-)
curl -s -X POST http://127.0.0.1:4464/token \
  -H 'Content-Type: application/json' \
  -d "$(jq -n --arg u admin --arg p "$PW" '{username:$u,password:$p}')"
# -> {"access_token":"<jwt>","transport_key":"<base64 AES key>","token_type":"bearer"}
```

Keep both values: `access_token` authenticates, `transport_key` decrypts
responses (section 2). Send `Authorization: Bearer <access_token>` on every
other call.

## 2. Encrypted responses

Many management responses come back as an envelope instead of plain JSON:

```json
{"iv": "<base64>", "data": "<base64>"}
```

`transport_key` from `/token` is the AES-256-GCM key (base64). The additional
authenticated data is the request context, `"<METHOD>:<path>"` (no query
string). Decrypt with the `cryptography` package the project already ships:

```python
import base64, json
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

key = base64.b64decode(transport_key)
def decrypt(payload, method, path):
    return json.loads(AESGCM(key).decrypt(
        base64.b64decode(payload["iv"]),
        base64.b64decode(payload["data"]),
        f"{method}:{path}".encode()))

# e.g. the answer of POST /agents
agent = decrypt(response, "POST", "/agents")
```

Observed in the walkthrough (re-verified 2026-12-22): every management
response is an envelope - `POST/GET /providers`,
`POST /providers/{name}/test-model/{model}`, `POST /agents`, `PUT /agents/{id}`,
`POST /agents/{id}/apps`, `PUT /agents/{id}/apps/{app}/enable`,
`POST /agents/{id}/runs` and `GET /agents/{id}/runs/{run_id}`. Only `/token`
is plain JSON. The `data:` lines of the run event stream are envelopes too.
Provider rows return a **masked** `api_key` - the real key is never echoed.

If you only need an id and do not want to decrypt, read it from the database:

```bash
sqlite3 data/cognithor.db "SELECT agent_id FROM agents WHERE name='doc-agent';"
```

## 3. Provider, model, agent, apps

The order matters: a provider row first, then the model link, then apps.

```bash
# provider - include headers_template when the endpoint needs extra headers
# (opencode-go needs x-opencode-session; without it test-model answers
# available=false). The key is read from its file, never echoed.
curl -s -X POST http://127.0.0.1:4464/providers \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d @- <<'JSON'
{"name": "go-demo", "base_url": "https://opencode.ai/zen/go/v1",
 "api_key": "<key>", "models": {"beam-contributor": "beam-contributor"},
 "headers_template": {"x-opencode-session": "<uuid>"}}
JSON

`models` uses the canonical `{"<model>": "<model>"}` dict stored by the
console (`ProviderRecord.models`); a plain list of names is also accepted,
but doctor reads the dict keys when checking registered models.

# test it before spending runs
# (the original 2026-12-22 run used subq-savant-1.4-free, which later returned 410 Gone)
curl -s -X POST http://127.0.0.1:4464/providers/go-demo/test-model/beam-contributor \
  -H "Authorization: Bearer $TOKEN"
# -> an envelope; decrypt with AAD "POST:/providers/go-demo/test-model/beam-contributor":
#    available true, latency_ms ~1000-1400, output_tokens 20-44

# create the agent (`name` is the only required field; the defaults are
# 1,000,000 context / 128 past actions, same as the console)
curl -s -X POST http://127.0.0.1:4464/agents \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name": "doc-agent"}'
# -> an envelope; decrypt with AAD "POST:/agents" and take agent_id

# link the model, install + enable the basic apps
curl -s -X PUT http://127.0.0.1:4464/agents/$AGENT \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"model_ref": "go-demo::beam-contributor"}'
for app in read_from_file write_to_file list_directory; do
  curl -s -X POST http://127.0.0.1:4464/agents/$AGENT/apps \
    -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -d "{\"app_id\": \"$app\"}"
  curl -s -X PUT http://127.0.0.1:4464/agents/$AGENT/apps/$app/enable \
    -H "Authorization: Bearer $TOKEN"
done
```

`POST /agents` without explicit values creates a 1,000,000-token /
128-past-actions agent (same defaults as the console).

## 4. Run a goal and read it back

```bash
curl -s -X POST http://127.0.0.1:4464/agents/$AGENT/runs \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"goal": "List the files in your working directory, then reply done.",
       "max_turns": 4, "temperature": 0.0}'
# -> an envelope; decrypt with AAD "POST:/agents/$AGENT/runs":
#    {"run_id":"e18fe...","status":"completed","turn_count":3,
#     "elapsed_seconds":..., "final_response":"...", "usage":{...}, "turns":[...]}
```

The POST is synchronous by default: it returns when the run ends. Add
`?background=true` to get a run id immediately, then poll (decrypt with AAD
`GET:/agents/$AGENT/runs/$RUN`):

```bash
curl -s http://127.0.0.1:4464/agents/$AGENT/runs/$RUN \
  -H "Authorization: Bearer $TOKEN"
```

`usage` carries `input_tokens`, `output_tokens`, `cost` and `model` per run.
The run's event stream (turns, commands, tool results, hints) is served as
server-sent events; each `data:` line is an encrypted envelope (same
`transport_key`), so decrypt it before reading the event JSON:

```bash
curl -sN "http://127.0.0.1:4464/agents/$AGENT/runs/$RUN/events?limit=100" \
  -H "Authorization: Bearer $TOKEN"
```

## 5. Where things live

- Databases: `data/cognithor.db` (agents, providers, apps, runs, past
  actions) and `data/cognithor_logs.db` - or `COGNITHOR_DATA_DIR` when set.
- Admin credential file: `~/.config/cognithor/bootstrap-admin-password`
  (override with `COGNITHOR_BOOTSTRAP_FILE`); rotate with
  `PUT /settings/users/me/password`. If the default file already exists (a
  second install on the same machine), the new one-time credential is written
  next to it as `bootstrap-admin-password.<sha256(data dir)[:8]>` (0600; the
  path is printed, never the password).
- Interactive equivalents: `python3 -m cli_service.server -i` (console) and
  `-s` (simulator).
