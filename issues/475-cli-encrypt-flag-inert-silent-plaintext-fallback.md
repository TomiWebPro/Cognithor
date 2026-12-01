# [P1] CLI `--encrypt` / `--no-encrypt` are inert at app creation; startup can report ENCRYPTED while serving a plaintext DB

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `cli_service/server.py:169-178` (flag definitions), `:224-234` (flag → `use_encryption` → stale driver downgrade), `:236`, `:258` (banner), `:262-270` (serves the import-time app)
  - `cli_service/server.py:35-40` (`PYSQLCIPHER_AVAILABLE` probe checks **only** `pysqlcipher3`), `:56-111` (`detect_db_encryption()` returns DB/config state, never the CLI flag)
  - `api_service/main.py:149-157` (module-level `app = create_app(use_encryption=detect_db_encryption())`)
  - `secure_db_service/service.py:42-57` (`_import_cipher_driver()` accepts `pysqlcipher3` **or** `sqlcipher3`)

## Problem

The normal (non-interactive) launch path computes `use_encryption` from the CLI flags, but that value never reaches the app that uvicorn serves:

```python
# cli_service/server.py:224-234
if args.no_encrypt:      use_encryption = False
elif args.encrypt:       use_encryption = True
else:                    use_encryption = detect_db_encryption()

if use_encryption and not PYSQLCIPHER_AVAILABLE:   # only pysqlcipher3 probed (:35-38)
    print_warning("Encryption requested but pysqlcipher3 not installed.")
    print_warning("Falling back to plain-text SQLite.")
    use_encryption = False
...
# :258 — the banner reflects the local variable
("Encryption", "ENCRYPTED" if use_encryption else "plain-text"),
...
# :263-268 — the SERVED app was already built at import time
from api_service.main import app as _app
uvicorn.run("api_service.main:app", host=host, port=port)
```

```python
# api_service/main.py:151-155 — CLI flags never arrive here
if __name__ != "__main__":
    use_enc = detect_db_encryption()
    app = create_app(use_encryption=use_enc)
```

`use_encryption` is used only for the status banner (`:258`) and a throwaway `ApiConfigManager` that reads host/port (`:240`); `api_service.main` builds the real app from `detect_db_encryption()` on import, which reads the DB/config state and ignores `--encrypt` / `--no-encrypt`. Two concrete failures on this checkout (`data/cognithor.db` has a plaintext SQLite header and no `database_encryption_enabled` config row, so `detect_db_encryption()` returns `False`):

1. `python -m cli_service.server --encrypt` prints **"Encryption: ENCRYPTED"** while uvicorn serves an app created with `use_encryption=False` — the operator's explicit request has zero effect on the running server. The inverse holds for `--no-encrypt` on an encrypted DB (banner says plain-text, app stays encrypted).
2. On a host with only **`sqlcipher3`** installed — a driver `secure_db_service` explicitly supports (`service.py:53-55`, added by the #219 fix) — `PYSQLCIPHER_AVAILABLE` is `False`, so `--encrypt` silently downgrades to plaintext at `:234` and a fresh install writes the JWT signing secret, password hashes and provider credentials in the clear. This is the exact silent-downgrade class #219 eliminated in `_get_driver()`, left live in the CLI startup guard.

Non-duplication: #219 (`done`) is the service-layer `_get_driver()` / `toggle_encryption()` fail-closed fix and explicitly calls `cli_service/server.py:231-234` "a startup guard that covers only CLI launch" — it never reports that guard's stale, single-driver probe or that the flag is discarded at app creation. #459 (`open`) is about a *poisoned config value* written through `PUT /settings`; it is not about the CLI flags being inert. No existing issue mentions `--encrypt`, `PYSQLCIPHER_AVAILABLE`, or `detect_db_encryption()` being bypassed by the CLI flags.

## Why it matters (vision link)

`VISION.md:8` advertises "security is JWT + AES-256-GCM + optional SQLCipher"; `VISION.md:26-27` requires "Safe by default … no secrets in code"; `VISION.md:31` lists "secrets" as a first-class audit lens. An operator's encryption decision driven by a false banner is worse than no encryption — precisely the failure #219 was filed to remove. `VISION.md:22-23` also requires a human-observable truthful state. Frozen-core exception (same class as #219): this is CLI/API startup code, not an `apps/<id>` fix; builders must flag the exception.

## Suggested fix

CLI/API startup only, one session (no app changes):

1. In `cli_service/server.py:35-40`, replace the `pysqlcipher3`-only probe with the same driver set `secure_db_service._import_cipher_driver()` accepts (`pysqlcipher3` or `sqlcipher3`) — derive `PYSQLCIPHER_AVAILABLE` from that shared helper so the two surfaces cannot drift again.
2. Make the CLI flags actually reach the served app: pass the resolved value into app creation instead of relying on the import-time `create_app()` in `api_service/main.py:151-155` (e.g. build the app explicitly in `main()` from `use_encryption` and serve that object, as the interactive branch already does at `:200-201`). `--encrypt` on a plaintext DB should fail closed with an actionable error or convert via the sanctioned toggle path — never just relabel the banner.
3. Fail closed when `--encrypt` is requested but no supported driver/key exists: do not silently set `use_encryption = False`; surface the error like #219's `NoCipherDriverError`.
4. Observe, don't assert: with a plaintext DB and only `sqlcipher3` present, run `--encrypt` and read the banner plus the live `/health` and `GET /settings/security` state — they must agree and credentials must not be written in the clear. Repeat `--no-encrypt` on an encrypted DB. Read the full output.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).
