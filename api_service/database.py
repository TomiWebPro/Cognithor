from __future__ import annotations

import base64
import hashlib
import os
import secrets
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

ProgressCallback = Callable[[int, int], None]

import bcrypt
from secure_db_service import SecureDbService
from secure_db_service.cache import TtlCache


DB_DIR = Path(os.environ.get("COGNITHOR_DATA_DIR")
              or Path(__file__).resolve().parent.parent / "data").expanduser().resolve()
DB_NAME = "cognithor.db"
DB_PATH = DB_DIR / DB_NAME

DEFAULT_CONFIG: dict[str, Optional[str]] = {
    "api_host": "0.0.0.0",
    "api_port": "4464",
    "secret_key": None,
    "algorithm": "HS256",
    "access_token_expire_minutes": "10",
    "app_name": "Cognithor",
    "app_version": "0.1.0",
    "encryption_key": None,
}


def _bcrypt_input(password: str) -> bytes:
    """Map an arbitrary-length password onto a fixed 44-byte bcrypt input.

    Issue #236: bcrypt rejects passwords longer than 72 bytes with
    ``ValueError``. Pre-hashing with SHA-256 (then base64) keeps every input
    under the limit without silent truncation — distinct passwords stay
    distinct. The 44-byte output always satisfies the 72-byte bound.
    """
    digest = hashlib.sha256(password.encode("utf-8")).digest()
    return base64.b64encode(digest)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(_bcrypt_input(password), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    try:
        if bcrypt.checkpw(_bcrypt_input(password), hashed.encode("utf-8")):
            return True
    except (ValueError, TypeError):
        pass
    # Legacy fallback: hashes written before the #236 pre-hash migration used
    # raw bcrypt. Accept them so existing accounts keep working; any new hash
    # written by hash_password() uses the pre-hashed form above.
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


# Issue #520: a fixed dummy hash so unknown-user logins pay the same bcrypt
# work factor as known-user logins (kills the timing oracle). Lazily
# initialized to keep module import fast.
_dummy_hash_lock = threading.Lock()
_DUMMY_HASH: Optional[str] = None


def _get_dummy_hash() -> str:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        with _dummy_hash_lock:
            if _DUMMY_HASH is None:
                _DUMMY_HASH = hash_password(secrets.token_urlsafe(32))
    return _DUMMY_HASH


class ApiConfigManager:
    def __init__(
        self,
        db_path: Optional[Path] = None,
        use_encryption: bool = False,
        service_name: str = "Cognithor",
        key_name: str = "db_key",
        key_env_var: Optional[str] = None,
        svc: Optional[SecureDbService] = None,
        cache_ttl: float = 60.0,
    ):
        self.db_path = db_path or DB_PATH
        self._cache = TtlCache(ttl_seconds=cache_ttl)
        if svc is not None:
            self._svc = svc
        else:
            self._svc = SecureDbService(
                db_path=self.db_path,
                use_encryption=use_encryption,
                wal_mode=True,
                retry_attempts=5,
                retry_delay_seconds=0.1,
                service_name=service_name,
                key_name=key_name,
                key_env_var=key_env_var,
            )
        self._init_tables()
        self._seed_defaults()

    def _init_tables(self) -> None:
        self._svc.execute_script("""
            CREATE TABLE IF NOT EXISTS api_config (
                id    INTEGER PRIMARY KEY AUTOINCREMENT,
                key   TEXT NOT NULL UNIQUE,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS api_users (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                username        TEXT NOT NULL UNIQUE,
                hashed_password TEXT NOT NULL,
                created_at      TEXT DEFAULT (datetime('now'))
            );
        """)

        try:
            self._svc.execute(
                "ALTER TABLE api_users ADD COLUMN token_version "
                "INTEGER NOT NULL DEFAULT 1"
            )
        except Exception:
            pass

        # Issue #339: provider administration (and other global surfaces) is
        # reserved for the operator/admin account. Existing installs promote
        # the seeded ``admin`` user; everyone else defaults to non-admin.
        try:
            self._svc.execute(
                "ALTER TABLE api_users ADD COLUMN is_admin "
                "INTEGER NOT NULL DEFAULT 0"
            )
        except Exception:
            pass

    def _seed_defaults(self) -> None:
        for key, default_value in DEFAULT_CONFIG.items():
            existing = self._svc.query_one(
                "SELECT value FROM api_config WHERE key = ?", (key,)
            )
            if existing is not None:
                continue
            if default_value is None:
                # Issue #474: the transport secret lives here — seed it like
                # every other secret slot instead of skipping it, so the
                # middleware's server-side key always exists.
                value = secrets.token_hex(32)
            else:
                value = default_value
            self._svc.execute(
                "INSERT INTO api_config (key, value) VALUES (?, ?)",
                (key, value),
            )

        admin = self._svc.query_one(
            "SELECT id FROM api_users WHERE username = ?", ("admin",)
        )
        # Issue #152: fresh installs must NEVER seed the publicly documented
        # admin/admin credential. Generate a random bootstrap password and
        # surface it once on stdout (visible in headless server logs); the
        # operator rotates it via PUT /settings/users/me/password. Core-layer
        # change is unavoidable (the leak is in the API seed logic, not an
        # app) — flagging the documented frozen-core exception like #108.
        self._bootstrap_admin_password: Optional[str] = None
        self._bootstrap_password_file: Optional[str] = None
        if admin is None:
            password = secrets.token_urlsafe(32)
            self.create_user("admin", password)
            self._bootstrap_admin_password = password
            # Issue #306: never print the live credential. Surface it once
            # through an operator-only 0600 file outside the FS-jail root
            # (the default jail covers the process CWD, i.e. the repo/data
            # tree). The path — not the password — is what stdout carries.
            cred_path = Path(
                os.environ.get("COGNITHOR_BOOTSTRAP_FILE") or (
                    Path.home() / ".config" / "cognithor" / "bootstrap-admin-password"
                )
            )
            try:
                cred_path.parent.mkdir(parents=True, exist_ok=True)
                # Deployability F1: the default credential path is shared by
                # every Cognithor install on the machine. A second install
                # must never overwrite the first one's one-time credential
                # (the first install's operator may not have read it yet).
                # When the default path is taken, namespace this install's
                # file by its data dir instead.
                if cred_path.exists():
                    suffix = hashlib.sha256(
                        str(DB_DIR).encode("utf-8")
                    ).hexdigest()[:8]
                    cred_path = cred_path.with_name(f"{cred_path.name}.{suffix}")
                    print(
                        f"[BOOTSTRAP] WARNING: the shared credential file is "
                        f"already used by another install; writing this "
                        f"install's to {cred_path}",
                        file=sys.stderr,
                        flush=True,
                    )
                fd = os.open(cred_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(f"username=admin\npassword={password}\n")
                try:
                    os.chmod(cred_path, 0o600)
                except OSError:
                    pass
                self._bootstrap_password_file = str(cred_path)
            except OSError as e:
                print(
                    f"[BOOTSTRAP] WARNING: could not write one-time credential "
                    f"file: {e}",
                    file=sys.stderr,
                    flush=True,
                )
                self._bootstrap_password_file = None
            print(
                "[BOOTSTRAP] Fresh install: created admin user with a random password.",
                flush=True,
            )
            if self._bootstrap_password_file:
                print(
                    "[BOOTSTRAP] One-time credential file: "
                    f"{self._bootstrap_password_file} (mode 0600). Read it, "
                    "store the password securely, then DELETE the file and rotate via "
                    "PUT /settings/users/me/password.",
                    flush=True,
                )
        elif self.verify_user("admin", "admin"):
            # Issue #306: the publicly documented default must never
            # authenticate. Keep serving, but admin/admin no longer logs in
            # (see verify_user) — this warning tells the operator to rotate.
            print(
                "[WARNING] Default admin/admin credential is still active. "
                "It can no longer be used to log in — rotate it immediately via "
                "PUT /settings/users/me/password "
                "or the interactive CLI connection info.",
                file=sys.stderr,
                flush=True,
            )

        # Issue #339: the seeded operator account is the single admin. Promote
        # it on every start so existing databases gain the flag by migration;
        # as a lockout guard, if no admin exists at all, promote the oldest
        # account instead.
        self._svc.execute(
            "UPDATE api_users SET is_admin = 1 WHERE username = ?", ("admin",)
        )
        if self._svc.query_one(
            "SELECT id FROM api_users WHERE is_admin = 1 LIMIT 1"
        ) is None:
            oldest = self._svc.query_one(
                "SELECT id FROM api_users ORDER BY id LIMIT 1"
            )
            if oldest is not None:
                self._svc.execute(
                    "UPDATE api_users SET is_admin = 1 WHERE id = ?",
                    (oldest["id"],),
                )

    def get_config(self, key: str, use_cache: bool = True) -> Optional[str]:
        if use_cache:
            cached = self._cache.get(f"config:{key}")
            if cached is not None:
                return cached
        row = self._svc.query_one(
            "SELECT value FROM api_config WHERE key = ?", (key,)
        )
        value = row["value"] if row else None
        if use_cache and value is not None:
            self._cache.set(f"config:{key}", value)
        return value

    def set_config(self, key: str, value: str) -> None:
        self._svc.execute(
            "INSERT OR REPLACE INTO api_config (key, value) VALUES (?, ?)",
            (key, value),
        )
        self._cache.invalidate(f"config:{key}")
        self._cache.invalidate("config:all")

    def toggle_encryption(
        self,
        enable: bool,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> bool:
        return self._svc.toggle_encryption(enable, progress_callback)

    def get_all_config(self, use_cache: bool = True) -> dict[str, str]:
        if use_cache:
            cached = self._cache.get("config:all")
            if cached is not None:
                return cached
        rows = self._svc.query("SELECT key, value FROM api_config")
        result = {r["key"]: r["value"] for r in rows}
        if use_cache:
            self._cache.set("config:all", result)
        return result

    def create_user(
        self, username: str, password: str, is_admin: bool = False
    ) -> bool:
        try:
            hashed = hash_password(password)
            self._svc.execute(
                "INSERT INTO api_users (username, hashed_password, is_admin) "
                "VALUES (?, ?, ?)",
                (username, hashed, int(is_admin)),
            )
            return True
        except Exception:
            return False

    def is_admin(self, username: str) -> bool:
        row = self._svc.query_one(
            "SELECT is_admin FROM api_users WHERE username = ?", (username,)
        )
        return bool(row["is_admin"]) if row is not None else False

    def verify_user(self, username: str, password: str) -> bool:
        # Issue #306: the publicly documented admin/admin default must never
        # authenticate, even on an upgraded DB where that row still verifies.
        if username == "admin" and password == "admin":
            return False
        row = self._svc.query_one(
            "SELECT hashed_password FROM api_users WHERE username = ?",
            (username,),
        )
        if row is None:
            # Issue #520: burn the same bcrypt work factor as the hit path
            # before returning False, so unknown vs known usernames are
            # indistinguishable by response time.
            try:
                verify_password(password, _get_dummy_hash())
            except Exception:
                pass
            return False
        try:
            return verify_password(password, row["hashed_password"])
        except Exception:
            return False

    def user_exists(self, username: str) -> bool:
        row = self._svc.query_one(
            "SELECT id FROM api_users WHERE username = ?", (username,)
        )
        return row is not None

    def get_token_version(self, username: str) -> int:
        row = self._svc.query_one(
            "SELECT token_version FROM api_users WHERE username = ?",
            (username,),
        )
        return row["token_version"] if row else 0

    def increment_token_version(self, username: str) -> int:
        self._svc.execute(
            "UPDATE api_users SET token_version = token_version + 1 "
            "WHERE username = ?",
            (username,),
        )
        row = self._svc.query_one(
            "SELECT token_version FROM api_users WHERE username = ?",
            (username,),
        )
        return row["token_version"] if row else 0
