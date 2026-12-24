---
name: deploy-cognithor
description: Install, initialize, start and verify a Cognithor backend on a Linux box, configure a provider and create one working agent. Use when asked to deploy, stand up, or smoke-test Cognithor on a fresh machine.
---

# Deploy Cognithor (agent-facing)

Goal: from a checkout with no prior state, produce a healthy server, a
configured provider, and one agent that completes a real run. Report the base
URL, the admin credential location (never the value), the agent id and the
proof-run result.

Time: ~10 minutes on a warm pip cache, ~15 on a cold one. No GPU, no network
services beyond pip and the LLM provider.

## Safety rules (read first)

- Use an **own port** (check `ss -ltn` first; if 4464 is taken pick 4470, 4471,
  ...). Never disturb a server you did not start.
- Use a **per-deployment HOME** so the credential file and keyring stay out of
  other installs: prefix every command with `HOME=$WORK/home` (mkdir it
  first). Existing installs no longer overwrite each other (per-install
  `bootstrap-admin-password.<8-hex>` suffix and `db_key.<sha256[:8]>` keyring
  entry), but a dedicated `HOME` keeps the throwaway deployment self-contained.
- Stop the server by the **exact PID you started** (`kill <pid>`); never
  `pkill -f`.
- Never print API keys or the admin password to the transcript. Keep them in
  0600 files and print only paths.

## 0. Layout

```bash
WORK=<a scratch dir you own>          # e.g. /tmp/deploy-cognithor
export HOME=$WORK/home && mkdir -p "$HOME"
cd <checkout>                        # the Cognithor source tree
PORT=4470                            # must be free
```

## 1. Install

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
pip install .
```

The plain install needs no system packages. Only the encryption extra needs
`libsqlcipher-dev`; do not use encryption here (`--no-encrypt` below).

## 2. Initialize the database

```bash
cognithor --init --no-encrypt          # same as: python -m cli_service.server --init --no-encrypt
```

- Creates `data/cognithor.db` and `data/cognithor_logs.db` in the checkout,
  seeds 4 providers and creates user `admin` with a random password.
- The password is written to `$HOME/.config/cognithor/bootstrap-admin-password`
  (0600) - or, when that shared file already belongs to another install, to a
  sibling `bootstrap-admin-password.<8-hex>` whose path is printed on stderr.
  The file holds **two lines**: `username=admin` and
  `password=<value>`. **Copy it to `$WORK/admin-password` (0600) and use that
  copy** - do not print it. Extract the password value for the login, and
  JSON-escape it (it may contain characters that break a naive JSON body).
- Keyring errors ("Failed to unlock the collection") are harmless in
  `--no-encrypt` mode.
- `init` does not ask questions; it is safe to re-run `python -m
  cli_service.onboarding status` to inspect.

## 3. Set the port

The persistent port lives in the database config (`api_config.api_port`).
Both `cognithor` and `python -m cli_service.server` also accept per-run
`--host` / `--port` overrides, which win over the stored config - handy when
you only need one run on another port.

```bash
python - <<'EOF'
import sqlite3
c = sqlite3.connect("data/cognithor.db")
c.execute("UPDATE api_config SET value=? WHERE key='api_port'", ("4470",))
c.commit()
EOF
```

## 4. Start the server

```bash
nohup python -m cli_service.server --no-encrypt > $WORK/server.log 2>&1 &
echo $! > $WORK/server.pid
for i in $(seq 1 30); do curl -sf http://127.0.0.1:4470/health && break; sleep 1; done
```

Healthy output: `{"status":"healthy",...}`. If it is not healthy after 30 s,
read `$WORK/server.log`, fix the cause, retry once; 3 failures = stop.

## 5. Authenticate

```bash
ADMIN_PW=$(grep '^password=' "$WORK/admin-password" | cut -d= -f2-)
TOKEN=$(ADMIN_PW="$ADMIN_PW" python3 -c 'import json,os; print(json.dumps({"username":"admin","password":os.environ["ADMIN_PW"]}))' \
  | curl -s -X POST http://127.0.0.1:4470/token \
      -H 'content-type: application/json' -d @- \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
unset ADMIN_PW
```

Use `-H "Authorization: Bearer $TOKEN"` on every API call below. Never echo
`$TOKEN` or the password.

**Read responses carefully:** `/token` returns plain JSON, but most other
responses that carry agent/provider data are **encrypted envelopes** (the
server protects sensitive responses; a `transport_key` is returned with the
token for clients that decrypt). Do not try to parse them. You own the local
database - read ids and state from it instead:

```bash
sqlite3 data/cognithor.db "SELECT agent_id,name,model_ref,context_window,max_past_actions FROM agents;"
sqlite3 data/cognithor.db "SELECT id,agent_id,status,input_tokens,output_tokens FROM agent_runs ORDER BY id DESC LIMIT 5;"
```

## 6. Configure a provider

The provider key must already be available to you (env var
`COGNITHOR_PROVIDER_API_KEY` or a 0600 file named in the task). Never ask for
it in chat and never write it into a file that gets committed.

```bash
curl -s -X POST http://127.0.0.1:4470/providers \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d "{\"name\":\"myprovider\",\"base_url\":\"https://api.example.com/v1\",
       \"api_key\":\"$COGNITHOR_PROVIDER_API_KEY\",
       \"models\":[\"my-model\"]}"
```

Add `headers_template` if the provider needs extra headers, e.g.
`{"x-opencode-session":"<uuid>"}` (opencode-go rejects requests without it:
HTTP 400 `MissingSessionID`). **For opencode-go set it in the same request
that creates the provider** - two clean-room deploy attempts (2026-12-20)
each burned 3 failed agent runs before adding it. `GET /providers` lists what
exists (keys are redacted, response may be encrypted).

## 7. Create a usable agent

The create step's defaults are now usable: the console prompts for
**1,000,000 context / 128 past actions** and `POST /agents` defaults to the same
values when you omit `context_window` / `max_past_actions` (both are ceilings -
pass a smaller value only if you know the deployment needs it). What the create
step does **not** set is the **model** and the **apps** - link a model and
install the basic apps afterwards (the console offers both; by API):

```bash
curl -s -X POST http://127.0.0.1:4470/agents \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"name":"deploy-agent","model_ref":"myprovider::my-model",
       "context_window":1000000,"max_past_actions":128}'
# -> the response may be an encrypted envelope; get the id from the DB:
#    sqlite3 data/cognithor.db "SELECT agent_id FROM agents WHERE name='deploy-agent';"
AGENT=<agent_id>
```

Install and enable the baseline apps:

```bash
for app in read_from_file write_to_file list_directory; do
  curl -s -X POST http://127.0.0.1:4470/agents/$AGENT/apps \
    -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
    -d "{\"app_id\":\"$app\"}"
  curl -s -X PUT http://127.0.0.1:4470/agents/$AGENT/apps/$app/enable \
    -H "Authorization: Bearer $TOKEN"
done
```

If the agent was created without a model: `PUT /agents/$AGENT` with
`{"model_ref":"myprovider::my-model"}`.

## 8. Verify

1. `curl -s http://127.0.0.1:4470/health` -> healthy.
2. `POST /providers/myprovider/test-model/my-model`.
   The old `"Expected 1 token, got N"` false negative is fixed: `available:false`
   is now a real failure (check the provider key, base URL, and required headers).
3. Proof run - the real check. The file apps are sandboxed to the checkout
   root, so the note **must live inside the checkout directory**:

```bash
echo "The launch code is ORBIT-42." > proof-note.txt
curl -s -X POST http://127.0.0.1:4470/agents/$AGENT/runs \
  -H "Authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d "{\"goal\":\"Read $(pwd)/proof-note.txt and reply with the launch code only.\",
       \"max_turns\":6,\"timeout_seconds\":180,\"temperature\":0.0}"
```

Poll the run from the database until it is final (the HTTP response may be an
encrypted envelope): `sqlite3 data/cognithor.db "SELECT id,status,
input_tokens,output_tokens,error FROM agent_runs ORDER BY id DESC LIMIT 1;"`.
Success = `status: completed` and the run's final answer (in the agent's
past actions) contains `ORBIT-42`.

## 9. Report

- Base URL and port; server PID; Cognithor version (`/health`).
- Admin user `admin`; password stored at `$WORK/admin-password` (say the path,
  not the value).
- Agent id, model ref, context window, past-action limit.
- Proof run: run id, status, turns, final answer.
- Anything that deviated from this skill.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| keyring "Failed to unlock" | harmless with `--no-encrypt`; ignore |
| `POST /token` 401 | wrong password, or passing the two-line credential file whole; extract the value with `grep '^password=' <file> | cut -d= -f2-` (or check stderr for the per-install `bootstrap-admin-password.<8-hex>` path) |
| `POST /token` 401 with the right password | the file is `username=...` + `password=...`; extract only the password and JSON-escape it |
| API response looks like `{"iv":...,"data":...}` | encrypted envelope - read state from `data/cognithor.db` instead of parsing it |
| provider HTTP 400 `MissingSessionID` | add the required header via `headers_template` (e.g. `x-opencode-session`) |
| file app: "access denied ... outside the allowed sandbox root" | put all task files inside the checkout directory |
| port already in use | restart with `--port <free port>` (per-run override) or update `api_config` and restart |
| test-model says `available:false` | a real failure now (the old `Expected 1 token` false negative is fixed): check the provider key, base URL and required headers |
| `data/` appears in site-packages | run from the checkout directory, not from elsewhere |
| server log shows cipher errors | you initialized an encrypted DB; redo with `--no-encrypt` on a fresh data dir |

## Stop conditions

- No provider key available: finish everything else, report "blocked: provider key".
- Server fails to start 3 times: report the log tail and stop.
- Disk below 10 GB free: stop.
