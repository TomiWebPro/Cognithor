# Running Cognithor on a remote host

Everything here was executed against a throwaway deployment (isolated `HOME`,
`COGNITHOR_DATA_DIR`, `COGNITHOR_BOOTSTRAP_FILE`, own port) on deploy HEAD
`29433018` on 2026-12-22; the numbers quoted are from that run. For the API's
login / encrypted-response details see [API-WALKTHROUGH.md](API-WALKTHROUGH.md);
for the console see [TUI-ONBOARDING-GUIDE.md](TUI-ONBOARDING-GUIDE.md).

## 1. What listens, and where

- The API server binds **every interface by default**: `api_host` is
  `0.0.0.0` (port 4464) in a fresh database, and the console shows
  `API: 0.0.0.0:4464`. Verified: a fresh server started with only `--port`
  listens on `0.0.0.0:<port>`.
- To restrict it, pass `--host 127.0.0.1` (or your private interface) per run,
  or change the stored port in the console (Connection Info -> Change API
  port). `--host` / `--port` override the stored config for that run only:

```bash
python3 -m cli_service.server --host 127.0.0.1 --port 4471   # verified: 127.0.0.1:4471
```

- `GET /health` is open; every other API call needs a token:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:4470/agents        # 401
PW=$(grep '^password=' ~/.config/cognithor/bootstrap-admin-password | cut -d= -f2-)
curl -s -X POST http://127.0.0.1:4470/token -H 'Content-Type: application/json' \
  -d "$(jq -n --arg u admin --arg p "$PW" '{username:$u,password:$p}')"      # access_token + transport_key
curl -s -H "Authorization: Bearer <access_token>" http://127.0.0.1:4470/agents # 200 (encrypted envelope)
```

## 2. There is no TLS in the server

The server starts uvicorn without any TLS arguments - there is no certificate
option. `POST /token` sends the admin password over the wire in clear, and the
`access_token` is a bearer credential. **Do not expose the port directly to
the internet.** Either:

- keep the server on a trusted network / VPN / SSH tunnel
  (`ssh -L 4464:127.0.0.1:4464 you@host`), or
- put a TLS-terminating reverse proxy (nginx, caddy, …) in front and let only
  the proxy reach the port, or
- bind `127.0.0.1` and reach it through the tunnel.

The response encryption (an encrypted envelope per management response, see
API-WALKTHROUGH.md) protects response bodies, not the request password - it is
not a TLS substitute.

## 3. Credentials on a remote host

- `init` writes a one-time admin credential file (`username=...`,
  `password=...`, mode **0600**) - default `~/.config/cognithor/bootstrap-admin-password`,
  or `COGNITHOR_BOOTSTRAP_FILE` if set. When that shared path already belongs to
  another install, the new one goes to `bootstrap-admin-password.<8 hex>`.
  Read it, store it, rotate the password (`PUT /settings/users/me/password`)
  and only then delete it. On a keyring install, each data dir also gets its
  own `db_key.<sha256(data dir)[:8]>` entry.
- Provider API keys are stored in the database and **masked** in API responses;
  they never appear in `/providers` output.
- `cognithor --doctor` checks the deployment (data dir, DBs, credential mode,
  providers, agents, server health) and prints fix hints without secrets.

## 4. Data and configuration

| What | Where |
|---|---|
| Databases, by default | `<checkout>/data/` (`cognithor.db`, `cognithor_logs.db`) |
| Override | `COGNITHOR_DATA_DIR=/srv/cognithor/data` |
| Admin credential | `COGNITHOR_BOOTSTRAP_FILE` (else `~/.config/cognithor/…`) |
| API bind | `api_config.api_host` / `api_port` in the DB, or `--host/--port` |
| Encryption key | `COGNITHOR_DB_KEY` or the keyring (encrypted mode only) |

Backups and upgrades: see [UPGRADE-AND-BACKUP.md](UPGRADE-AND-BACKUP.md).

## 5. Checklist for a remote deployment

1. `cognithor --init` (or `python -m cli_service.server --init`; add `--no-encrypt` for a plain-text DB); store and rotate the admin password before deleting the credential file.
2. Decide the bind: reverse proxy or tunnel -> `--host 127.0.0.1`; trusted LAN -> leave the default.
3. Start the server under a supervisor (systemd, tmux, …) - it runs in the foreground.
4. Firewall: allow only the proxy / VPN port, never the API port from the internet.
5. `cognithor --doctor` for a self-check, then `GET /health` from the client.
6. Keep the console (`-i`) local to the host (it can change the port and rotate the frontend password).
