# [P1] Fresh-install admin password is written in cleartext to headless logs on every boot

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/database.py:119-136` — `_seed_defaults` generates a random bootstrap password and prints it to stdout
  - `cli_service/onboarding.py:75-79` — `cmd_init` prints the same value a second time
  - `api_service/database.py:137-144` — pre-existing `admin`/`admin` rows only emit a stderr warning and keep serving

## Problem

Issue #152 (done) replaced the hardcoded `admin`/`admin` seed with a random password, but its builder implemented "surface it once" by printing the **live login credential** to stdout:

```python
# api_service/database.py:120-131
if admin is None:
    password = secrets.token_urlsafe(32)
    self.create_user("admin", password)
    self._bootstrap_admin_password = password
    print("[BOOTSTRAP] Fresh install: created admin user with a random password.", flush=True)
    print(f"[BOOTSTRAP] username=admin password={password}", flush=True)
```

```python
# cli_service/onboarding.py:75-79
bootstrap_pw = getattr(config_mgr, "_bootstrap_admin_password", None)
if bootstrap_pw:
    ...
    print(f"  admin password: {bootstrap_pw}")
```

`POST /token` authenticates against this exact value and mints full JWTs, so it is the credential guarding the entire API. In the normal headless deployment (`uvicorn api_service.main:app` under systemd / Docker / CI), stdout is captured into the journal, container logs and build output, which are retained, replicated to log aggregators and readable by a much wider set of principals than the API database itself. The `Shown once — store it securely` claim (`database.py:132-135`) is therefore false: it is shown once to the operator **and** persistently to anyone with log access.

Aggravating factor: on an upgraded DB where `admin`/`admin` still verifies, the service emits only a warning (`database.py:137-144`) and keeps serving the publicly documented credential — so such an install has a working default login *plus* its replacement sitting in logs.

This is a distinct exposure channel from #152 (the hardcoded seed, now done), #285 (the `/onboarding/passkey` HTTP endpoint), #188 (the CLI QR server) and #153/#209/#282 (credential echoes in API *responses*). None of them names cleartext disclosure of the bootstrap credential through service logs/stdout.

## Why it matters (vision link)

VISION.md:27 "Safe by default: … no secrets in code" (by extension, no live secrets in service logs) and VISION.md:31, which lists "secrets" as a first-class security lens. VISION.md:8 makes JWT the security boundary of the whole system; a credential that is silently copied into long-lived logs nullifies that boundary before an attacker ever touches the API.

## Suggested fix

API-layer change (the same unavoidable frozen-core auth exception already used by #152/#182/#194/#285), one session:

1. Remove both `print` calls (`api_service/database.py:124-135`, `cli_service/onboarding.py:79`). Never write the credential to stdout/stderr.
2. Surface it once through an operator-only, out-of-band channel: e.g. write a `0600` one-time file under a path outside the FS-jail root, or issue a single-use setup token that is exchanged for a password at first login (the option #152 originally asked for). Document where the operator retrieves it.
3. On a pre-existing DB where `admin`/`admin` still verifies, refuse to serve or force rotation instead of warning-and-continuing (`database.py:137-144`).

Observe, don't assert: start against a fresh temp DB in headless mode and confirm no credential appears in captured stdout/stderr, that the operator can still obtain it via the new channel, and that `POST /token` with it returns a bearer token while `admin`/`admin` returns 401. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

