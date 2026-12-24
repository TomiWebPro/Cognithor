# Upgrade, Backup and Restore

This page covers moving an existing Cognithor deployment to newer code,
backing up and restoring its databases, and what happens with encryption.
It was verified on 2026-12-20 against deploy/ux-onboarding (`abd9eb8`,
Python 3.14.4, plain-text SQLite) by upgrading a database created with the
older `37fdd2a` code and restoring a backup of it.

## Where the data lives

- `data/cognithor.db` - agents, providers, apps, users, API config
- `data/cognithor_logs.db` - structured logs
- `~/.config/cognithor/bootstrap-admin-password` - the one-time admin
  credential file written by `init` (delete it after storing the password;
  it holds `username=admin` + `password=<value>` - log in with only the value
  after `password=`). It is a **shared path**: a second init on the same
  machine never overwrites it - that install writes
  `bootstrap-admin-password.<sha256(data dir)[:8]>` instead (see README step
  4). Set `COGNITHOR_BOOTSTRAP_FILE` to move it to a
  per-install path before running `init` (or before a first server boot that
  creates the admin on an empty database).

The `data/` directory is resolved **relative to the installed package**, not
the current directory. Running the installed package from outside the source
checkout writes/reads `.../site-packages/data/` (deployability finding F8).
Run the server from the checkout root, or set the working layout
deliberately, and back up the directory the server actually uses.

## Upgrade

1. Stop the server (Ctrl-C). The shutdown is clean (`Application shutdown
   complete`); no state is lost on a clean stop.
2. Keep a backup first (below).
3. Get the new code, reinstall dependencies, restart:

   ```bash
   git pull
   pip install .
   python3 -m cli_service.server --no-encrypt
   ```

4. Check `curl -s http://127.0.0.1:4464/health`.

What we measured on the `37fdd2a` -> `abd9eb8` upgrade [M]:

- The new server opened the old database and started healthy with no
  migration step and no manual action.
- Schema comparison before/after: **18 tables, identical columns and
  indexes, `PRAGMA user_version` 0 in both**. In this version pair the
  upgrade is a no-op at the database level.
- The two agents created under the old code were still listed, all 4 seeded
  providers were intact, and the pre-upgrade admin password still returned
  HTTP 200 from `POST /token`.

There is no migration framework with a version counter, so an upgrade that
*does* change the schema is applied by the new code at startup. Always take
the backup in step 2, and read the server log on first start after an
upgrade.

If the port changed in `api_config` (the TUI Connection Info screen is
read-only for the port), edit the `api_config` row directly before starting,
or use the API config endpoint.

## Backup

The database runs in **WAL mode**. Copying the file with `cp` while the
server is running can miss recent writes that are still in the `-wal` file.
Two safe options:

```bash
# A. server stopped (simplest)
cp -p data/cognithor.db data/cognithor_logs.db ~/backups/

# B. server running - consistent online backup
sqlite3 data/cognithor.db ".backup '$HOME/backups/cognithor-$(date +%F-%H%M%S).db'"
```

Then verify:

```bash
sqlite3 ~/backups/cognithor-<stamp>.db "PRAGMA integrity_check; SELECT count(*) FROM agents;"
# ok
```

If the database is **encrypted**, the plain `sqlite3` commands above cannot
open it (they would fail with *file is not a database*). Use the SQLCipher
export recipe under [Encryption](#encryption) instead.

### Online backup of an encrypted database

The backup API equivalent for SQLCipher is an export into an attached
encrypted database. With the server running and `COGNITHOR_DB_KEY` in the
environment:

```bash
mkdir -p ~/backups
python3 - <<'EOF'
import os
from pysqlcipher3 import dbapi2   # the driver from the encryption extra

key = os.environ["COGNITHOR_DB_KEY"]
backup_dir = os.path.expanduser("~/backups")
for name in ("cognithor.db", "cognithor_logs.db"):
    conn = dbapi2.connect(f"data/{name}")
    conn.execute(f"PRAGMA key = '{key}'")
    conn.execute(f"ATTACH DATABASE '{backup_dir}/{name}' AS bk KEY '{key}'")
    conn.execute("SELECT sqlcipher_export('bk')")
    conn.execute("DETACH DATABASE bk")
    conn.commit()
    conn.close()
EOF
```

The source is read under a snapshot, so writes the server accepts during the
export are not half-copied; the backup carries the same key. Verify it and
restore it like a plain-text backup (stop the server, copy the files back,
remove `-wal`/`-shm`, start with `--encrypt`):

```bash
python3 - <<'EOF'
import os
from pysqlcipher3 import dbapi2
key = os.environ["COGNITHOR_DB_KEY"]
conn = dbapi2.connect(os.path.expanduser("~/backups/cognithor.db"))
conn.execute(f"PRAGMA key = '{key}'")
print(conn.execute("PRAGMA integrity_check").fetchone()[0],
      conn.execute("SELECT count(*) FROM agents").fetchone()[0])
EOF
```

Verified [M] 2026-12-21 on a throwaway encrypted deployment (Python 3.12.16 +
pysqlcipher3 1.2.0, own port 4476): with 3 seeded agents and the server
accepting more agent creations during the export, the export took 1.3 s, the
backup passed `integrity_check` with 5 agents (the snapshot), and a second
server booted from the restored files on port 4477 - healthy, admin login 200,
the same 5 agents in the restored database.

## Restore

```bash
# 1. stop the server
# 2. put the backup in place and drop stale WAL files
cp -p ~/backups/cognithor-<stamp>.db data/cognithor.db
rm -f data/cognithor.db-wal data/cognithor.db-shm
# 3. start the server again
python3 -m cli_service.server --no-encrypt
```

Verified [M]: after restoring a backup taken from the running server, the
restarted server was healthy and both agents were present with
`integrity_check` = ok.

## Encryption

Encrypted storage needs the encryption extra (`pip install '.[encryption]'`,
with `libsqlcipher-dev` on Debian/Ubuntu) and a key from `COGNITHOR_DB_KEY`
or the system keyring.

- Without the driver, `init` **fails closed** with
  `NoCipherDriverError: Encryption requested but neither pysqlcipher3 nor
  sqlcipher3 is installed; refusing to fall back to plaintext SQLite.` -
  it never silently writes a plaintext database [M].
- Setting `COGNITHOR_DB_KEY` against an existing **plaintext** database does
  not encrypt it: the tool reports plain-text endpoint access and keeps
  working on the plaintext file [M]. Encryption is a choice made when the
  database is opened, so an existing deployment is converted with the two
  shipped commands below.
- Keep the key outside the repository and never in a shell history file.

### Running an encrypted deployment (quickstart)

Prerequisites: **Python 3.12** (the pinned `pysqlcipher3` does not build on
3.14), `libsqlcipher-dev`, and `pip install '.[encryption]'`.

1. **Decide where the key comes from.** Either export `COGNITHOR_DB_KEY` with
   a long random value (e.g. `python3 -c 'import secrets; print(secrets.token_hex(32))'`,
   stored in a 0600 file you source, never in the repo), or rely on a working
   OS keyring (per-install entry `db_key.<sha256(data dir)[:8]>`). On a headless box without a keyring, encrypted `init` **refuses
   to invent a key** - the env var is the supported path [C]
   (`secure_db_service/key_manager.py`: the env key wins; with no keyring it
   logs *refusing to substitute a known key* and returns no key).
2. **Initialise encrypted**: `cognithor --init` (same as
   `python3 -m cli_service.server --init`, without `--no-encrypt`), or answer `y` to *Enable database encryption?* in
   the TUI. This fails closed without the SQLCipher driver.
3. **Start the server**: `python3 -m cli_service.server --encrypt`, or plain
   `python3 -m cli_service.server` - it detects the DB mode and asks for the
   key from the env/keyring [C] (`cli_service/server.py`, `--encrypt` /
   `--no-encrypt` force a mode). Check `curl -s http://127.0.0.1:4464/health`.
4. **Check the install**: `cognithor --doctor` reports the SQLCipher driver,
   whether the DBs are encrypted, and whether the admin credential is present.
5. **Back up** with the SQLCipher export under
   [Online backup of an encrypted database](#online-backup-of-an-encrypted-database);
   converting later uses the `encrypt`/`decrypt` commands below.

Caveats: there is no key rotation; if the key is lost the database is
unreadable (the key is never stored in the DB). Keep the key out of the same
backups as the database.

### Converting an existing deployment (plain-text <-> encrypted)

Stop the server first (the commands rewrite the database files in place), take
the backup above, and run one of:

```bash
# plain-text -> encrypted   (needs the encryption extra + COGNITHOR_DB_KEY)
COGNITHOR_DB_KEY=<key> python -m secure_db_service.encrypt

# encrypted -> plain-text
COGNITHOR_DB_KEY=<key> python -m secure_db_service.decrypt
```

Then start the server in the matching mode (`python3 -m cli_service.server
--encrypt` or `--no-encrypt`) and check `/health`.

Verified [M] 2026-12-20 on a throwaway deployment (Python 3.12.16 +
pysqlcipher3 1.2.0, own port, 3 agents seeded over the API):

- `encrypt` converted **both** `cognithor.db` and `cognithor_logs.db`; both
  files were then unreadable as plaintext, and the server booted with
  `--encrypt` + `COGNITHOR_DB_KEY`, served the same 3 agents and accepted the
  pre-conversion admin password (HTTP 200).
- `decrypt` converted them back; the plaintext server served the same 3
  agents with the same password.
- A bug found here was fixed on this branch (`e7c540c`): the conversion used
  to toggle the main DB twice (the config manager and the tracker share
  `data/cognithor.db`), so it aborted after converting the main DB and left
  the log DB plaintext. Reinstall the package to pick the fix up.
- On Python 3.14 the conversion cannot run: pysqlcipher3 1.2.0 does not build
  there (see the install note in the README). Use Python 3.12.
- Without `COGNITHOR_DB_KEY` in the environment the key is read from the
  system keyring; on a headless box you will also see the harmless
  `Failed to get key ... Failed to unlock the collection!` line.

## Checklist

- [ ] Backup taken and `integrity_check` ok
- [ ] Server stopped before replacing files
- [ ] Old admin password still logs in after the upgrade
- [ ] `/health` 200 and the agent list looks right
- [ ] Encryption key (if used) available to the new process
