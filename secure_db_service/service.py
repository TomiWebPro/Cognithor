from __future__ import annotations
import contextvars
import logging
import os

import sqlite3
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Callable, Optional, Union

# Turn/request-scoped connection shared by one SecureDbService instance
# (issue #554). Stored as an (owner, connection) pair so two services backed
# by different DB files never reuse each other's connection — a module-global
# bare connection would reintroduce the #461 cross-DB leak.
_request_cnx: contextvars.ContextVar[tuple | None] = (
    contextvars.ContextVar("_secure_db_request_cnx", default=None)
)
# Stored value is (owner_service, sqlite3.Connection): connection() reuses it
# only when the owner IS self, so a LogDatabase insert can never run on the
# main-DB handle the API middleware pinned (issue #461).

from .key_manager import (
    DEFAULT_KEY_ENV_VAR,
    NoEncryptionKeyError,
    get_or_create_key,
    resolve_key,
)

ProgressCallback = Callable[[int, int], None]


def _sql_escape(val: str) -> str:
    return val.replace("'", "''")


logger = logging.getLogger(__name__)


class DegradedError(RuntimeError):
    """Raised when database is corrupted and service enters degraded mode."""


class NoCipherDriverError(RuntimeError):
    """Encryption was requested but no SQLCipher driver is importable."""


def _import_cipher_driver():
    """Return a SQLCipher dbapi2 module, or None if none is installed.

    Importing is side-effect free: the caller decides what to do when no
    driver is available instead of having this helper silently downgrade.
    """
    try:
        from pysqlcipher3 import dbapi2 as cipher
        return cipher
    except ImportError:
        pass
    try:
        from sqlcipher3 import dbapi2 as cipher
        return cipher
    except ImportError:
        return None


class _DegradedCursor:
    lastrowid = 0
    rowcount = -1

    def fetchall(self):
        return []

    def fetchone(self):
        return None

    def __iter__(self):
        return iter([])


class _DegradedConnection:
    row_factory = None

    def execute(self, sql, params=None):
        return _DegradedCursor()

    def executescript(self, sql):
        pass

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass

    def iterdump(self):
        return iter([])

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class SecureDbService:
    def __init__(
        self,
        db_path: str | Path,
        use_encryption: bool = False,
        wal_mode: bool = True,
        retry_attempts: int = 5,
        retry_delay_seconds: float = 0.1,
        service_name: str = "Cognithor",
        key_name: str = "db_key",
        key_env_var: Optional[str] = None,
    ):
        self.db_path = Path(db_path)
        self.use_encryption = use_encryption
        self.wal_mode = wal_mode
        self.retry_attempts = retry_attempts
        self.retry_delay_seconds = retry_delay_seconds
        self.service_name = service_name
        self.key_name = key_name
        self.key_env_var = key_env_var
        self._cipher_module = None
        self._cipher_available = False
        self._cached_key: str | None = None
        self._generation = 0
        self._lock = threading.Lock()

        self.degraded = False
        self.degraded_reason = ""

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Issue #318: secret-bearing DBs must be owner-only regardless of the
        # host umask. The dir holds the JWT signing secret, password hashes
        # and provider keys; the file is created 0644 by default otherwise.
        try:
            os.chmod(self.db_path.parent, 0o700)
        except OSError:
            logger.warning(
                "Could not chmod data dir %s to 0700", self.db_path.parent
            )

    def is_degraded(self) -> bool:
        return self.degraded

    def recover(self) -> None:
        self.degraded = False
        self.degraded_reason = ""

    def _get_driver(self):
        if not self.use_encryption:
            return sqlite3
        if self._cipher_module is not None:
            return self._cipher_module
        cipher = _import_cipher_driver()
        if cipher is None:
            # Fail closed. Silently returning sqlite3 here used to rewrite the
            # caller's security request and write the DB dump in the clear
            # while status surfaces still claimed it was encrypted (issue #219).
            raise NoCipherDriverError(
                "Encryption requested but neither pysqlcipher3 nor sqlcipher3 "
                "is installed; refusing to fall back to plaintext SQLite."
            )
        with closing(cipher.connect(":memory:")) as conn:
            if not conn.execute("PRAGMA cipher_version").fetchone():
                raise NoCipherDriverError("The installed database driver does not provide SQLCipher.")
        self._cipher_module = cipher
        self._cipher_available = True
        return cipher

    def _get_encryption_key(self) -> Optional[str]:
        if not self.use_encryption:
            return None
        resolved = resolve_key(
            use_encryption=True,
            service_name=self.service_name,
            key_name=self.key_name,
            env_var=self.key_env_var,
        )
        if resolved is None and self._cached_key:
            return self._cached_key
        return resolved

    def connect(self) -> sqlite3.Connection:
        if self.degraded:
            return _DegradedConnection()
        driver = self._get_driver()
        encryption_key = self._get_encryption_key()

        if self.use_encryption and not encryption_key:
            raise NoEncryptionKeyError(
                "Encryption requested but no encryption key is available. "
                f"Set {DEFAULT_KEY_ENV_VAR} or store a key in the system "
                "keyring; refusing to use a published fallback key."
            )

        for attempt in range(self.retry_attempts):
            conn = None
            try:
                conn = driver.connect(str(self.db_path))
                # Issue #318: harden the file itself — SQLite creates it 0644
                # under a standard umask, exposing the signing secret to any
                # local user. Owner-only, right after creation.
                try:
                    os.chmod(self.db_path, 0o600)
                except OSError:
                    logger.warning(
                        "Could not chmod database file %s to 0600", self.db_path
                    )

                if encryption_key:
                    conn.execute(f"PRAGMA key = '{_sql_escape(encryption_key)}'")
                    conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()

                if self.wal_mode:
                    conn.execute("PRAGMA journal_mode=WAL")

                conn.execute("PRAGMA foreign_keys=ON")
                conn.row_factory = driver.Row

                return conn

            except driver.OperationalError as e:
                if conn is not None:
                    conn.close()
                if "database is locked" in str(e).lower() and attempt < self.retry_attempts - 1:
                    logger.warning(
                        "Database locked, retrying in %ss (attempt %d/%d)",
                        self.retry_delay_seconds,
                        attempt + 1,
                        self.retry_attempts,
                    )
                    time.sleep(self.retry_delay_seconds)
                else:
                    logger.error("Failed to connect: %s", e)
                    raise

            except Exception as e:
                if conn is not None:
                    conn.close()
                err_str = str(e).lower()
                if "file is not a database" in err_str or "not a database" in err_str:
                    reason = (
                        f"Database file {self.db_path} is corrupted or "
                        f"encrypted with wrong key: {e}"
                    )
                    logger.critical(reason)
                    raise
                logger.error("Unexpected error connecting to database: %s", e)
                raise

        raise RuntimeError(f"Could not connect to database after {self.retry_attempts} attempts")

    @contextmanager
    def connection(self) -> sqlite3.Connection:
        # Issue #554: reuse the turn-scoped connection of THIS service only.
        # Each reuse runs in a SAVEPOINT with a per-call commit, so a failed
        # step still rolls back only its own write and a successful call is
        # durable immediately — identical to the old per-call connection,
        # minus the connect/chmod/PRAGMA/close cycle every accessor paid.
        scoped = _request_cnx.get()
        if scoped is not None:
            owner, conn = scoped
            if owner is self:
                conn.execute("SAVEPOINT cognithor_call")
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK TO cognithor_call")
                    conn.execute("RELEASE cognithor_call")
                    raise
                else:
                    conn.execute("RELEASE cognithor_call")
                    conn.commit()
                return
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def request_connection(self) -> sqlite3.Connection:
        conn = self.connect()
        if self.use_encryption and not self.degraded:
            # pysqlcipher3's implicit transaction handling commits before
            # SAVEPOINT/RELEASE. Let the per-call savepoints own transactions.
            conn.isolation_level = None
        token = _request_cnx.set((self, conn))
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            _request_cnx.reset(token)
            conn.close()

    def execute(
        self,
        sql: str,
        params: Optional[list | tuple | dict] = None,
    ) -> sqlite3.Cursor:
        with self.connection() as conn:
            return conn.execute(sql, params or [])

    def execute_many(
        self,
        sql: str,
        params_list: list[list | tuple | dict],
    ) -> None:
        with self.connection() as conn:
            conn.executemany(sql, params_list)

    def execute_script(self, sql: str) -> None:
        # Issue #554: DDL always uses a dedicated connection. sqlite's
        # executescript() implicitly commits any pending transaction, which
        # would release a turn-scoped savepoint out from under its caller.
        # DDL runs once per service instance (#523), so no sharing is lost.
        conn = self.connect()
        try:
            conn.executescript(sql)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def execute_script_once(self, key: str, sql: str) -> None:
        """Run DDL at most once per service instance (issue #523).

        Service delegates (TimeService, NotesManager, ...) are constructed
        fresh on nearly every accessor call and each constructor re-issues
        ``CREATE TABLE IF NOT EXISTS``. The statements are idempotent but
        the round trips are not free. The first call runs the script and
        records ``key``; later calls with the same key are no-ops. Table
        schemas are unchanged, and a new instance (new DB path/process)
        still runs everything once.
        """
        done = getattr(self, "_ddl_done", None)
        if done is None:
            done = set()
            self._ddl_done = done
        if key in done:
            return False
        self.execute_script(sql)
        done.add(key)
        return True

    def query(
        self,
        sql: str,
        params: Optional[list | tuple | dict] = None,
    ) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute(sql, params or []).fetchall()

    def query_one(
        self,
        sql: str,
        params: Optional[list | tuple | dict] = None,
    ) -> Optional[sqlite3.Row]:
        with self.connection() as conn:
            row = conn.execute(sql, params or []).fetchone()
            return row

    def insert(
        self,
        sql: str,
        params: Optional[list | tuple | dict] = None,
    ) -> int:
        with self.connection() as conn:
            cur = conn.execute(sql, params or [])
            return cur.lastrowid

    def table_info(self, table_name: str) -> list[sqlite3.Row]:
        return self.query(f"PRAGMA table_info({table_name})")

    def table_exists(self, table_name: str) -> bool:
        row = self.query_one(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        )
        return row is not None

    def _transfer(
        self,
        src_conn,
        dst_path,
        dst_key,
        progress_callback: Optional[ProgressCallback] = None,
    ):
        driver = self._get_driver()
        dst_conn = driver.connect(str(dst_path))
        try:
            if dst_key:
                dst_conn.execute(f"PRAGMA key = '{_sql_escape(dst_key)}'")
            dst_conn.execute("PRAGMA journal_mode=DELETE")
            dst_conn.execute("PRAGMA foreign_keys=OFF")

            script = "".join(src_conn.iterdump())
            dst_conn.executescript(script)
            if progress_callback:
                progress_callback(1, 1)

            dst_conn.execute("PRAGMA foreign_keys=ON")
            dst_conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except Exception:
            dst_conn.close()
            raise
        dst_conn.close()

    def toggle_encryption(
        self,
        enable: bool,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> bool:
        with self._lock:
            if enable == self.use_encryption:
                return False

            if self.degraded:
                raise DegradedError(
                    f"Cannot toggle encryption: database is in degraded mode: {self.degraded_reason}"
                )

            if enable and self._cipher_module is None and _import_cipher_driver() is None:
                # Check before any key generation or temp-file write so a
                # failed enable cannot leave a plaintext DB or a stale flag.
                raise NoCipherDriverError(
                    "Cannot enable encryption: neither pysqlcipher3 nor "
                    "sqlcipher3 is installed. Install a SQLCipher driver "
                    "before enabling encryption."
                )

            generated_key: str | None = None
            if enable:
                generated_key = get_or_create_key(
                    service_name=self.service_name,
                    key_name=self.key_name,
                )

            import time as _time
            temp_path = self.db_path.with_suffix(f".{int(_time.time())}.tmp")
            backup_path = self.db_path.with_suffix(".bak")
            # Issue #318: the migration dump is a full plaintext copy of the
            # live DB (signing secret included). Pre-create it owner-only
            # before any bytes land, and guarantee no world-readable remnant
            # survives a failed toggle.
            fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            os.close(fd)
            try:
                os.chmod(temp_path, 0o600)
            except OSError:
                logger.warning("Could not chmod migration temp %s to 0600", temp_path)

            old_use_encryption = self.use_encryption
            old_cipher_module = self._cipher_module

            src_conn = self.connect()
            try:
                self.use_encryption = enable
                self._cipher_module = None

                if enable:
                    dst_key = self._get_encryption_key() or generated_key
                    if dst_key is None:
                        raise NoEncryptionKeyError(
                            "Cannot enable encryption: no key is available. "
                            f"Set {DEFAULT_KEY_ENV_VAR} or configure a keyring key."
                        )
                else:
                    dst_key = None

                self._cached_key = dst_key
                self._transfer(src_conn, temp_path, dst_key, progress_callback)
            except Exception:
                if temp_path.exists():
                    temp_path.unlink()
                self.use_encryption = old_use_encryption
                self._cipher_module = old_cipher_module
                self._cached_key = None
                src_conn.close()
                raise
            src_conn.close()

            if backup_path.exists():
                backup_path.unlink()
            try:
                os.replace(self.db_path, backup_path)
                os.replace(temp_path, self.db_path)
            finally:
                # Issue #318: a failed enable/disable must never leave the
                # plaintext migration dump behind. After a successful swap
                # temp_path no longer exists, so this is a no-op then.
                try:
                    if temp_path.exists():
                        temp_path.unlink()
                except OSError:
                    pass
            # The live file was just replaced; keep it owner-only regardless
            # of umask (#318).
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                logger.warning("Could not chmod database file %s to 0600", self.db_path)

            for suffix in ("-wal", "-shm"):
                stale = self.db_path.with_name(self.db_path.name + suffix)
                if stale.exists():
                    stale.unlink()

            backup_path.unlink(missing_ok=True)
            self._generation += 1

        return True

    def vacuum(self) -> None:
        self.execute("VACUUM")

    def backup(self, target_path: str | Path) -> None:
        # Issue #463: the destination must mirror the source's driver and key.
        # sqlite3.Connection.backup() copies DECRYPTED pages, so opening the
        # target with stock sqlite3 silently wrote a plaintext, world-readable
        # copy of an encrypted DB (JWT signing secret included).
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.close(fd)
        try:
            os.chmod(target, 0o600)
        except OSError:
            logger.warning("Could not chmod backup file %s to 0600", target)
        driver = self._get_driver()
        encryption_key = self._get_encryption_key()
        if self.use_encryption and not encryption_key:
            raise NoEncryptionKeyError(
                "Encryption requested but no encryption key is available. "
                f"Set {DEFAULT_KEY_ENV_VAR} or store a key in the system "
                "keyring; refusing to write a plaintext backup."
            )
        src_conn = self.connect()
        try:
            dst_conn = driver.connect(str(target))
            try:
                if encryption_key:
                    dst_conn.execute(f"PRAGMA key = '{_sql_escape(encryption_key)}'")
                src_conn.backup(dst_conn)
                dst_conn.commit()
            finally:
                dst_conn.close()
        finally:
            src_conn.close()

    @contextmanager
    def transaction(self) -> sqlite3.Connection:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def run_transaction(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        with self.transaction() as conn:
            return fn(conn)
