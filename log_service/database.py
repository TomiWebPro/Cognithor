from __future__ import annotations
import logging
import os
from pathlib import Path
from typing import Callable, Optional

from secure_db_service import SecureDbService

ProgressCallback = Callable[[int, int], None]

from .models import LogEntry, LogLevel


# Issue #325: hard ceiling on stored rows; insert() prunes beyond this.
MAX_LOG_ROWS = 20000
_MAX_LOG_ROWS = MAX_LOG_ROWS


DB_DIR = Path(os.environ.get("COGNITHOR_DATA_DIR")
              or Path(__file__).resolve().parent.parent / "data").expanduser().resolve()
DB_NAME = "cognithor_logs.db"
DB_PATH = DB_DIR / DB_NAME

logger = logging.getLogger(__name__)


class LogDatabaseCorruptedError(RuntimeError):
    """Refusing to open or recreate a log DB that may be encrypted (#300)."""


class LogDatabase:
    def __init__(
        self,
        db_path: Optional[Path] = None,
        use_encryption: bool = False,
        service_name: str = "Cognithor",
        key_name: str = "db_key",
        key_env_var: Optional[str] = None,
    ):
        self.db_path = Path(db_path) if db_path else DB_PATH
        self._svc_kwargs = dict(
            db_path=self.db_path,
            use_encryption=use_encryption,
            wal_mode=True,
            retry_attempts=5,
            retry_delay_seconds=0.1,
            service_name=service_name,
            key_name=key_name,
            key_env_var=key_env_var,
        )
        self._svc = SecureDbService(**self._svc_kwargs)
        self._init_db()

    def _recover(self) -> None:
        # Issue #300: NEVER delete the file. A "not a database" error on a
        # present file almost always means wrong key / wrong driver for an
        # ENCRYPTED log — unlinking would permanently destroy the audit
        # trail. Fail closed and require an explicit operator action.
        if self.db_path.exists():
            raise LogDatabaseCorruptedError(
                f"Log database {self.db_path} cannot be opened with "
                f"use_encryption={self._svc_kwargs['use_encryption']}: it may "
                "be encrypted with a different key/driver. Refusing to delete "
                "it — back it up, then remove it explicitly if a fresh log is "
                "really intended."
            )
        self._svc = SecureDbService(**self._svc_kwargs)

    def _init_db(self) -> None:
        try:
            self._svc.execute_script("""
                CREATE TABLE IF NOT EXISTS log_entries (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp   TEXT NOT NULL,
                    level       TEXT NOT NULL,
                    folder      TEXT NOT NULL,
                    file        TEXT NOT NULL,
                    line        INTEGER,
                    raw_error   TEXT,
                    message     TEXT,
                    created_at  TEXT DEFAULT (datetime('now'))
                );

                CREATE INDEX IF NOT EXISTS idx_log_entries_level
                    ON log_entries(level);
                CREATE INDEX IF NOT EXISTS idx_log_entries_folder
                    ON log_entries(folder);
                CREATE INDEX IF NOT EXISTS idx_log_entries_timestamp
                    ON log_entries(timestamp);
            """)
        except Exception as e:
            err = str(e).lower()
            if "not a database" in err or "file is not a database" in err:
                self._recover()
                self._svc.execute_script("""
                    CREATE TABLE IF NOT EXISTS log_entries (
                        id          INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp   TEXT NOT NULL,
                        level       TEXT NOT NULL,
                        folder      TEXT NOT NULL,
                        file        TEXT NOT NULL,
                        line        INTEGER,
                        raw_error   TEXT,
                        message     TEXT,
                        created_at  TEXT DEFAULT (datetime('now'))
                    );

                    CREATE INDEX IF NOT EXISTS idx_log_entries_level
                        ON log_entries(level);
                    CREATE INDEX IF NOT EXISTS idx_log_entries_folder
                        ON log_entries(folder);
                    CREATE INDEX IF NOT EXISTS idx_log_entries_timestamp
                        ON log_entries(timestamp);
                """)
            else:
                raise

    def insert(self, entry: LogEntry) -> int:
        # Issue #325: bound the store — cap field widths and prune to a row
        # ceiling in the same call so the log DB cannot grow without bound.
        if entry.raw_error:
            entry.raw_error = entry.raw_error[:8000]
        if entry.message:
            entry.message = entry.message[:8000]
        row_id = self._svc.insert(
            """INSERT INTO log_entries
               (timestamp, level, folder, file, line, raw_error, message)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                entry.timestamp,
                entry.level,
                entry.folder,
                entry.file,
                entry.line,
                entry.raw_error,
                entry.message,
            ),
        )
        try:
            self._svc.execute(
                """DELETE FROM log_entries WHERE id NOT IN (
                       SELECT id FROM log_entries ORDER BY id DESC LIMIT ?
                   )""",
                (_MAX_LOG_ROWS,),
            )
        except Exception:
            pass
        return row_id

    def query(
        self,
        level: Optional[str] = None,
        folder: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict]:
        conditions = []
        params = []

        if level:
            conditions.append("level = ?")
            params.append(level)
        if folder:
            conditions.append("folder = ?")
            params.append(folder)

        where = " AND ".join(conditions) if conditions else "1=1"
        params.extend([limit, offset])

        rows = self._svc.query(
            f"SELECT * FROM log_entries WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            params,
        )
        return [dict(r) for r in rows]

    def count_by_level(self, folder: Optional[str] = None) -> list[dict]:
        where = "WHERE folder = ?" if folder else ""
        params = (folder,) if folder else ()
        rows = self._svc.query(
            f"SELECT level, COUNT(*) as count FROM log_entries {where} GROUP BY level",
            params,
        )
        return [dict(r) for r in rows]

    def count_by_folder(self, level: Optional[str] = None) -> list[dict]:
        where = "WHERE level = ?" if level else ""
        params = (level,) if level else ()
        rows = self._svc.query(
            f"SELECT folder, COUNT(*) as count FROM log_entries {where} GROUP BY folder",
            params,
        )
        return [dict(r) for r in rows]

    def delete_older_than(self, days: int) -> int:
        cur = self._svc.execute(
            "DELETE FROM log_entries WHERE timestamp < datetime('now', ?)",
            (f"-{days} days",),
        )
        return cur.rowcount

    def toggle_encryption(
        self,
        enable: bool,
        progress_callback: Optional[ProgressCallback] = None,
    ) -> bool:
        try:
            return self._svc.toggle_encryption(enable, progress_callback)
        except Exception as e:
            err = str(e).lower()
            if "not a database" in err or "file is not a database" in err:
                # Issue #300: _recover() now fails closed on a present file;
                # a partially-toggleable state must surface, not self-heal
                # by wiping the log.
                raise LogDatabaseCorruptedError(
                    f"Cannot toggle log encryption on {self.db_path}: {e}"
                ) from e
            raise

    def vacuum(self) -> None:
        self._svc.vacuum()

    def backup(self, target_path: str | Path) -> None:
        self._svc.backup(target_path)
