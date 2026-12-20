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
  note it is a **shared path**, a second init on the same machine overwrites
  it - see README step 4)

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
  working on the plaintext file [M]. Encryption is a choice made at `init`
  time; to convert an existing deployment you must export/import into a new
  encrypted database (not exercised here - the encryption extra was not
  installed in this test).
- Keep the key outside the repository and never in a shell history file.

## Checklist

- [ ] Backup taken and `integrity_check` ok
- [ ] Server stopped before replacing files
- [ ] Old admin password still logs in after the upgrade
- [ ] `/health` 200 and the agent list looks right
- [ ] Encryption key (if used) available to the new process
