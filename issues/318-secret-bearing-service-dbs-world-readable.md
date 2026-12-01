# [P1] Secret-bearing service DBs and plaintext migration dumps are created world-readable (0644)

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `secure_db_service/service.py:109` — `self.db_path.parent.mkdir(parents=True, exist_ok=True)` creates the data dir with default perms; no `chmod`/`umask` anywhere in the Python source
  - `secure_db_service/service.py:170` — `driver.connect(str(self.db_path))` lets SQLite create the file with its default 0644 mode
  - `secure_db_service/service.py:344-367` — encryption toggle writes a full plaintext copy to a predictable `data/cognithor.db.<epoch>.tmp` (also 0644) before `os.replace`
  - `api_service/database.py:15-17,19-28,92-108` — that DB seeds `secret_key` (the live JWT signing secret) plus user password hashes and provider config
  - `api_service/auth.py:34-52` — JWTs are signed with that `secret_key`

## Problem

The databases that hold the project's security boundary are created with the
OS default 0644 mode and never hardened. Observed on this checkout:

```
$ stat -c '%a %n' data/cognithor.db data/cognithor_logs.db
644 data/cognithor.db
644 data/cognithor_logs.db
$ grep -rn 'chmod\|umask' --include='*.py' .
(no matches)
```

`cognithor.db` contains `api_config.secret_key` (the JWT signing secret),
`api_users.hashed_password` and provider rows. With 0644, any local user or
process on the host can read them without going through the agent, the API, or
the filesystem jail at all. The encryption-disable path makes a second exposure:
`secure_db_service/service.py:345` writes a predictable-timestamp full plaintext
dump (`data/cognithor.db.<epoch>.tmp`) with the same 0644 mode and only unlinks
it on the success/`except` paths shown at `:368-375`.

## Why it matters (vision link)

`VISION.md:26-27`: "Safe by default: ... no secrets in code"; `VISION.md:8`
declares JWT + AES-256-GCM + optional SQLCipher the security boundary. A
world-readable signing secret defeats that boundary at the filesystem layer:
an attacker who can read the file can forge valid JWTs for every agent.
`VISION.md:31` lists "secrets" as a first-class security lens.

This is not already filed. Open #182 describes the *agent* reaching the same DB
through the FS jail (`sqlite_query` / `read_from_file`) because `data/` sits
under the default allowed root; its fix (deny-list service paths in the app
jail) does nothing about OS-level permissions, and this finding requires no
agent access whatsoever. Open #219 covers silent plaintext fallback and #300
covers encrypted-log deletion on recovery — neither addresses file mode. No
issue in `issues/` mentions permissions, `chmod` or `umask`.

## Suggested fix

Infrastructure/security fix, one session; no app-dir work involved:

1. Harden the DB directory and file at creation in
   `secure_db_service/service.py`: create the parent dir with mode 0700 and
   `os.chmod` the SQLite file to 0600 immediately after `driver.connect()` at
   `:170` (and again after any `_transfer`/`os.replace`), so all service DBs
   are owner-only regardless of the host umask.
2. Give the plaintext `.<epoch>.tmp` migration dump (`:345-367`) the same 0600
   mode before writing, and guarantee cleanup in a `finally` so a failed
   enable/disable cannot leave a world-readable plaintext secret file behind.
3. Verify on a fresh boot: `stat -c '%a %n' data/*.db*` must report 600 (dir
   700), and a POST/PUT encryption-toggle round trip must leave no `.tmp`
   file behind. Confirm the API still authenticates with a JWT signed by the
   same secret.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

