# [P0] Service DB lives inside the default FS jail root — agent can read the live JWT signing secret via sqlite_query/read_from_file

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `api_service/database.py:15-17` (`DB_PATH = PROJECT_ROOT / "data" / "cognithor.db"`)
  - `api_service/database.py:19-28` (`DEFAULT_CONFIG["secret_key"]`)
  - `api_service/database.py:92-108` (`_seed_defaults`: `secrets.token_hex(32)` at `:102`)
  - `api_service/auth.py:34-52` (JWTs signed with that `secret_key`)
  - `apps/_lib/path_guard.py:35-48` (default roots = process cwd + system temp dir)
  - `apps/_lib/path_guard.py:99-136` (`resolve_fs_path` allows anything under those roots)
  - `apps/sqlite_query/handler.py:165-209` (jail check, then model-supplied SQL runs on the resolved DB)
  - `apps/read_from_file/handler.py:49-135` (same path, raw byte read)

## Problem

The filesystem jail's default allowed root is the current working directory, and
the service database — which stores the JWT signing secret, user password
hashes and config — is itself under that root:

```python
# api_service/database.py:15-17
DB_DIR = Path(__file__).resolve().parent.parent / "data"   # <repo>/data
DB_NAME = "cognithor.db"
DB_PATH = DB_DIR / DB_NAME

# apps/_lib/path_guard.py:47-48
if not roots:
    roots = [default_root or os.getcwd(), tempfile.gettempdir()]
```

`_seed_defaults` generates the real 32-byte secret at
`api_service/database.py:102` (`secrets.token_hex(32)`), and `auth.py:50-52`
signs every access token with it. Neither `sqlite_query`'s path guard nor
`read_from_file` excludes service files, so an agent that prompts for
`data/cognithor.db` passes the jail check by design:

```python
# apps/sqlite_query/handler.py:165-209
db_abs = resolve_fs_path(db_path, app_config=app_config, must_exist=True, expect="file")
conn = sqlite3.connect(Path(db_abs).as_uri() + "?mode=ro", ..., uri=True)
cur.execute(query, tuple(query_params))      # model-supplied SQL on the live DB
```

Verified read-only on this checkout (`app_config={}`, cwd = repo root):

```
resolve_fs_path("data/cognithor.db", app_config={}) -> /home/tomi/Cognithor/data/cognithor.db
execute_sqlite_query("data/cognithor.db",
    "SELECT key, length(value) FROM api_config WHERE key='secret_key'", {})
  -> success=True, query_mode='read-only', rows=[['secret_key', 20]]
```

(On this audit box the value is a short test secret; on a real install it is the
64-hex-character token from `:102`.) `read_from_file` with an appropriate
`offset` likewise returns raw page bytes containing `secret_key`. With
`allow_write=true, confirm_write=true` — both model-supplied — the same tool can
`UPDATE api_config` or insert a user, destroying auth integrity. Note that
`data/` is a deployed service directory, not an agent scratch workspace, so no
per-agent config needs to be loosened to reach it.

## Why it matters (vision link)

VISION.md:8 advertises "security is JWT + AES-256-GCM + optional SQLCipher" and
VISION.md:26-27 requires "safe by default … no secrets in code"; VISION.md:31
lists "secrets" as a first-class audit area. A jail that contains the credential
store it is meant to protect collapses the boundary: a model can read the
signing key and forge an admin JWT, or mutate auth state, through an app that is
advertised as jailed. VISION.md:22-23 also requires a human in the simulator to
see what the agent sees — the secret lands in a tab/result the human never
expects from a "safe" filesystem app.

## Suggested fix

Core/gate-unavoidable: the jail policy helper is gate-owned and the DB location
is deployment-owned, so an app-only patch cannot close this cleanly.

1. Move service DBs (`cognithor.db`, `cognithor_logs.db`) out of the agent
   workspace root — e.g. to a dedicated `~/.cognithor/` or `var/` directory that
   is never used as a default `fs_allow_roots` entry — and make the default
   workspace root a subdirectory that contains no service state.
2. Add a hard deny-list to `apps/_lib/path_guard.py` for service DB files,
   `.git/`, key/credential files and token files, evaluated *before* the
   allowed-roots check, that no per-agent `fs_allow_roots`/`allowed_roots`
   value can override. Apply it uniformly to `sqlite_query`, the fs apps and
   `terminal` (which already consults the guard through `resolve_fs_path`).
3. Observe via `python -m cli_service.server -s`: `SELECT * FROM api_config`
   against the service DB (and a raw `read_from_file` of it) is denied with an
   observable policy error, while a scratch SQLite DB/workspace file still
   works. Keep the no-encryption local-dev path functional.

This is distinct from #153 (the `/settings` HTTP response leaked the same
secret — a response-redaction fix, not a filesystem/SQL channel), #031 (fixed
the DB *path* guard but left cwd as a permitted root, which contains the DB),
and #013/#079/#136/#177 (all concern paths escaping *outside* the roots; here
the sensitive path is inside by design).

## Builder notes

Fixed on `build/test` (commit subject: `fix: 182-service-db-inside-fs-jail-jwt-secret-exposure`). Lowest-numbered open issue needing a shared helper; the whole listed candidate tail (052/071/…/160) was already `done`. No `apps/_lib/` edit (gate-owned, COORDINATION.md:19/24) and no core / README / BATCH-QUEUE / queues edit. Both named read channels now refuse service-owned paths through an identical local `_service_path_error()` stand-in, marked for mechanical replacement by gate's shared deny-list:

- `apps/sqlite_query/handler.py`: after `resolve_fs_path`, refuse a denied `dbPath` before opening any connection, in both read-only and explicit write mode; observable error + `past_action_summary` render in the rebuilt tab.
- `apps/read_from_file/handler.py`: after `resolve_fs_path`, refuse a denied file before any byte is read; same observable error shape.
- The local guard runs on the fully resolved (symlink-followed) path and ignores `app_config`, so no `fs_allow_roots`/`allowed_roots` value can override it. Denied: `<repo>/data/` (live `cognithor.db` / `cognithor_logs.db`), `<repo>/.git/`, `endpoint_config.json`, and key/credential-style names.
- `proposals/_lib-requests.md`: appended the "Local action this run (issue #182)" note to the existing gate-owned path-guard request; gate must still extend the guard to the other writing apps and `terminal` and move service state out of the default jail root (steps 1/2 of the issue are deployment/gate work, not builder work).

Observed (not asserted) at the handler level with a scratch `data/cognithor.db`: `SELECT key, value FROM api_config`, an explicit `allow_write+confirm_write` `UPDATE`, a raw `read_from_file`, and a per-agent root-override attempt all return `Service configuration paths are not accessible to apps (issue #182)`; a normal workspace file still reads successfully. Verified with `python3 tests/sim_observe.py` (exit 0) and `python3 -m pytest tests/test_apps_file_search.py -q` (no new failures).
