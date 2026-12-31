from __future__ import annotations

import datetime
import importlib.util
import json
import logging
import secrets
import string
from pathlib import Path
from typing import Optional

from secure_db_service import SecureDbService
from secure_db_service.cache import TtlCache

from .models import AppManifest, AppParameter, AppRecord, AgentAppRecord
from .source_guard import source_file_import_error

logger = logging.getLogger(__name__)


def validate_icon(icon: str) -> bool:
    if not icon:
        return False
    if icon.strip() != icon:
        return False
    return 1 <= len(icon) <= 2


def generate_app_id() -> str:
    chars = string.ascii_lowercase + string.digits
    # Issue #487: CSPRNG draw (was random.choices — guessable). Same alphabet/length.
    return ''.join(secrets.choice(chars) for _ in range(8))


def _manifest_from_module(module) -> AppManifest:
    raw = module.MANIFEST
    if isinstance(raw, dict):
        raw = AppManifest(
            app_id=raw.get("app_id", raw.get("name", "")),
            name=raw.get("name", raw.get("app_id", "")),
            description=raw.get("description", ""),
            version=raw.get("version", "1.0.0"),
            author=raw.get("author", "system"),
            icon=raw.get("icon", "extension"),
            parameters=[AppParameter(**p) if isinstance(p, dict) else p for p in raw.get("parameters", [])],
            outputs=[AppParameter(**o) if isinstance(o, dict) else o for o in raw.get("outputs", [])],
            requires_confirmation=raw.get("requires_confirmation", False),
            timeout_seconds=raw.get("timeout_seconds", 30),
            config_schema=raw.get("config_schema", []),
        )
    return raw


def _manifest_to_json(manifest: AppManifest) -> str:
    return json.dumps({
        "app_id": manifest.app_id,
        "name": manifest.name,
        "description": manifest.description,
        "version": manifest.version,
        "author": manifest.author,
        "icon": manifest.icon,
        "parameters": [vars(p) for p in manifest.parameters],
        "outputs": [vars(o) for o in manifest.outputs],
        "requires_confirmation": manifest.requires_confirmation,
        "timeout_seconds": manifest.timeout_seconds,
        "config_schema": manifest.config_schema,
    })


class AppRegistry:
    def __init__(self, svc: SecureDbService, cache_ttl: float = 60.0):
        self._svc = svc
        self._cache = TtlCache(ttl_seconds=cache_ttl)
        # Result of the last scan_apps_directory() reconciliation (#348):
        # {"removed": [app_id, ...], "skipped": bool}.
        self.last_reconciliation: dict = {"removed": [], "skipped": False}
        self._init_db()

    def _init_db(self) -> None:
        self._svc.execute_script("""
            CREATE TABLE IF NOT EXISTS apps (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                app_id                TEXT NOT NULL UNIQUE,
                name                  TEXT NOT NULL,
                description           TEXT DEFAULT '',
                version               TEXT DEFAULT '1.0.0',
                author                TEXT DEFAULT 'system',
                type                  TEXT DEFAULT 'builtin',
                icon                  TEXT DEFAULT '◆',
                manifest              TEXT,
                directory             TEXT,
                is_available          INTEGER DEFAULT 1,
                requires_confirmation INTEGER DEFAULT 0,
                timeout_seconds       INTEGER DEFAULT 30,
                created_at            TEXT DEFAULT (datetime('now')),
                updated_at            TEXT DEFAULT (datetime('now'))
            );
        """)

    def _ensure_unique_app_id(self) -> str:
        for _ in range(100):
            aid = generate_app_id()
            existing = self._svc.query_one(
                "SELECT id FROM apps WHERE app_id = ?", (aid,)
            )
            if not existing:
                return aid
        raise RuntimeError("Failed to generate unique app ID")

    def _invalidate_cache(self, app_id: Optional[str] = None) -> None:
        self._cache.invalidate("apps:all")
        self._cache.invalidate("apps:available")
        if app_id:
            self._cache.invalidate(f"app:{app_id}")

    def register_app(self, manifest: AppManifest, directory: Optional[str] = None) -> AppRecord:
        if manifest.icon and not validate_icon(manifest.icon):
            raise ValueError(f"Invalid icon '{manifest.icon}': must be 1-2 unicode code points")
        app_id = manifest.app_id or self._ensure_unique_app_id()
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        manifest_json = _manifest_to_json(manifest)
        self._svc.execute(
            """INSERT INTO apps
                (app_id, name, description, version, author, type, icon,
                 manifest, directory, is_available, requires_confirmation,
                 timeout_seconds, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                app_id, manifest.name, manifest.description, manifest.version,
                manifest.author, manifest.type if hasattr(manifest, 'type') and manifest.type else 'builtin',
                manifest.icon, manifest_json, directory,
                1, manifest.requires_confirmation, manifest.timeout_seconds,
                now, now,
            ),
        )
        row = self._svc.query_one("SELECT * FROM apps WHERE app_id = ?", (app_id,))
        return self._row_to_record(row)

    def unregister_app(self, app_id: str) -> bool:
        existing = self.get_app(app_id, use_cache=False)
        if existing is None:
            return False
        self._svc.execute("DELETE FROM apps WHERE app_id = ?", (app_id,))
        self._invalidate_cache(app_id)
        return True

    def get_app(self, app_id: str, use_cache: bool = True) -> Optional[AppRecord]:
        if use_cache:
            cached = self._cache.get(f"app:{app_id}")
            if cached is not None:
                return cached
        row = self._svc.query_one(
            "SELECT * FROM apps WHERE app_id = ?", (app_id,)
        )
        if row is None:
            return None
        rec = self._row_to_record(row)
        if use_cache:
            self._cache.set(f"app:{app_id}", rec)
        return rec

    def list_apps(self, use_cache: bool = True) -> list[AppRecord]:
        if use_cache:
            cached = self._cache.get("apps:all")
            if cached is not None:
                return cached
        rows = self._svc.query("SELECT * FROM apps ORDER BY name")
        result = [self._row_to_record(r) for r in rows]
        if use_cache:
            self._cache.set("apps:all", result)
        return result

    def list_available_apps(self, use_cache: bool = True) -> list[AppRecord]:
        if use_cache:
            cached = self._cache.get("apps:available")
            if cached is not None:
                return cached
        rows = self._svc.query(
            "SELECT * FROM apps WHERE is_available = 1 ORDER BY name"
        )
        result = [self._row_to_record(r) for r in rows]
        if use_cache:
            self._cache.set("apps:available", result)
        return result

    def update_app(
        self,
        app_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        version: Optional[str] = None,
        icon: Optional[str] = None,
        is_available: Optional[bool] = None,
        manifest: Optional[str] = None,
        requires_confirmation: Optional[bool] = None,
        timeout_seconds: Optional[int] = None,
        directory: Optional[str] = None,
    ) -> Optional[AppRecord]:
        existing = self.get_app(app_id, use_cache=False)
        if existing is None:
            return None
        if icon is not None and not validate_icon(icon):
            raise ValueError(f"Invalid icon '{icon}': must be 1-2 unicode code points")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            """UPDATE apps SET
                name = COALESCE(?, name),
                description = COALESCE(?, description),
                version = COALESCE(?, version),
                icon = COALESCE(?, icon),
                is_available = COALESCE(?, is_available),
                manifest = COALESCE(?, manifest),
                requires_confirmation = COALESCE(?, requires_confirmation),
                timeout_seconds = COALESCE(?, timeout_seconds),
                directory = COALESCE(?, directory),
                updated_at = ?
             WHERE app_id = ?""",
            (name, description, version, icon,
             int(is_available) if is_available is not None else None,
             manifest,
             int(requires_confirmation) if requires_confirmation is not None else None,
             timeout_seconds, directory, now, app_id),
        )
        self._invalidate_cache(app_id)
        return self.get_app(app_id)

    def scan_apps_directory(
        self, apps_dir: str, *, refresh_managed: bool = False,
    ) -> list[AppRecord]:
        registered: list[AppRecord] = []
        apps_path = Path(apps_dir)
        self.last_reconciliation = {"removed": [], "skipped": False}
        if not apps_path.is_dir():
            # A missing/unreadable apps root is a failed scan, not proof that
            # every app was deleted (#348): leave the registry untouched.
            self.last_reconciliation["skipped"] = True
            return registered

        apps_root = apps_path.resolve()
        scanned_dirs: set[Path] = set()
        seen_names: set[str] = set()

        for entry in sorted(apps_path.iterdir()):
            if not entry.is_dir():
                continue
            manifest_path = entry / "manifest.py"
            if not manifest_path.exists():
                continue
            import_error = source_file_import_error(apps_path, entry, "manifest.py")
            if import_error:
                logger.warning(
                    "Refusing to import manifest for app directory %r: %s",
                    entry.name, import_error,
                )
                continue
            try:
                spec = importlib.util.spec_from_file_location(
                    f"{entry.name}.manifest", str(manifest_path)
                )
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                if not hasattr(module, "MANIFEST"):
                    continue
                manifest = _manifest_from_module(module)
                manifest.type = "builtin"
                if manifest.name in seen_names:
                    logger.warning("Duplicate app name '%s' in %s", manifest.name, entry)
                seen_names.add(manifest.name)
                scanned_dirs.add(entry.resolve())
                existing = self.get_app(manifest.app_id)
                if existing is not None:
                    if refresh_managed:
                        # Intentional reset path (see
                        # reset_apps_to_manifest_defaults): restore every
                        # column from the manifest. Never the boot default.
                        self.update_app(
                            app_id=existing.app_id,
                            name=manifest.name,
                            description=manifest.description,
                            version=manifest.version,
                            icon=manifest.icon,
                            is_available=True,
                            manifest=_manifest_to_json(manifest),
                            requires_confirmation=manifest.requires_confirmation,
                            timeout_seconds=manifest.timeout_seconds,
                            directory=str(entry),
                        )
                    else:
                        # Issue #492: the registry is authoritative over the
                        # startup scan. Operator-managed columns (name,
                        # description, icon, is_available,
                        # requires_confirmation, timeout_seconds — all
                        # writable via PUT /apps/{app_id}) survive a reboot;
                        # only genuinely derived manifest metadata is
                        # refreshed (the manifest JSON blob, the version it
                        # carries, and the scanned directory). A deliberately
                        # disabled app stays disabled across restarts.
                        manifest_json = _manifest_to_json(manifest)
                        if (existing.version, existing.manifest, existing.directory) != (
                            manifest.version, manifest_json, str(entry),
                        ):
                            self.update_app(
                                app_id=existing.app_id,
                                version=manifest.version,
                                manifest=manifest_json,
                                directory=str(entry),
                            )
                    registered.append(existing)
                else:
                    record = self.register_app(manifest, directory=str(entry))
                    registered.append(record)
            except Exception:
                logger.error("Failed to load app from %s", entry, exc_info=True)
                continue

        self.last_reconciliation["removed"] = self._reconcile_missing_apps(
            apps_root, scanned_dirs
        )
        return registered

    def reset_apps_to_manifest_defaults(self, apps_dir: str) -> list[AppRecord]:
        """Intentionally restore every registry row from on-disk manifests.

        Issue #492: the boot scan no longer rewrites operator-managed columns
        as a side effect, so reverting to manifest defaults is a deliberate
        operator action through this method — never an implicit consequence of
        restarting. Deleted-directory pruning (#348) still applies.

        Note on deleted rows: a hard-deleted row whose directory still holds a
        valid manifest is re-discovered (a present directory is a present app;
        distinguishing an operator delete from a never-registered app would
        need a tombstone table). To durably remove an app, delete its directory
        (pruned by reconciliation) or set is_available=False (now durable).
        """
        return self.scan_apps_directory(apps_dir, refresh_managed=True)

    def _reconcile_missing_apps(
        self, apps_root: Path, scanned_dirs: set[Path]
    ) -> list[str]:
        """Drop registry rows whose app directory no longer exists (#348).

        Only rows pointing at a directory *inside* the scanned root are
        candidates. A directory that still exists but whose manifest failed to
        import is kept, and custom registrations outside this root are never
        touched, so a transient scan failure cannot wipe a valid registry.
        """
        removed: list[str] = []
        for row in self._svc.query("SELECT app_id, directory FROM apps"):
            directory = row["directory"]
            if not directory:
                continue
            try:
                app_path = Path(directory).resolve()
                if apps_root not in app_path.parents:
                    continue
                if app_path in scanned_dirs or app_path.exists():
                    continue
            except (OSError, RuntimeError):
                continue
            if self.unregister_app(row["app_id"]):
                removed.append(row["app_id"])
                logger.warning(
                    "Removed app '%s' from the registry: directory %r no longer exists",
                    row["app_id"], directory,
                )
        return removed

    def _manifest_to_record(self, manifest: AppManifest, directory: Optional[str] = None) -> AppRecord:
        return AppRecord(
            app_id=manifest.app_id,
            name=manifest.name,
            description=manifest.description,
            version=manifest.version,
            author=manifest.author,
            type="builtin",
            icon=manifest.icon,
            manifest=json.dumps({
                "app_id": manifest.app_id,
                "name": manifest.name,
                "description": manifest.description,
                "version": manifest.version,
                "author": manifest.author,
                "icon": manifest.icon,
                "parameters": [vars(p) for p in manifest.parameters],
                "outputs": [vars(o) for o in manifest.outputs],
                "requires_confirmation": manifest.requires_confirmation,
                "timeout_seconds": manifest.timeout_seconds,
            }),
            directory=directory,
            is_available=True,
            requires_confirmation=manifest.requires_confirmation,
            timeout_seconds=manifest.timeout_seconds,
        )

    def _row_to_record(self, row) -> AppRecord:
        return AppRecord(
            id=row["id"],
            app_id=row["app_id"],
            name=row["name"],
            description=row["description"],
            version=row["version"],
            author=row["author"],
            type=row["type"],
            icon=row["icon"],
            manifest=row["manifest"],
            directory=row["directory"],
            is_available=bool(row["is_available"]),
            requires_confirmation=bool(row["requires_confirmation"]),
            timeout_seconds=row["timeout_seconds"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


class AgentAppManager:
    def __init__(self, svc: SecureDbService):
        self._svc = svc
        self._init_db()

    def _init_db(self) -> None:
        self._svc.execute_script("""
            CREATE TABLE IF NOT EXISTS agent_apps (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id      TEXT NOT NULL,
                app_id        TEXT NOT NULL,
                is_enabled    INTEGER DEFAULT 1,
                config        TEXT,
                installed_at  TEXT DEFAULT (datetime('now')),
                updated_at    TEXT DEFAULT (datetime('now')),
                UNIQUE(agent_id, app_id)
            );
        """)

    def install_app(
        self,
        agent_id: str,
        app_id: str,
        config: Optional[str] = None,
    ) -> Optional[AgentAppRecord]:
        existing = self._svc.query_one(
            "SELECT id FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        if existing is not None:
            return None
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            """INSERT INTO agent_apps
                (agent_id, app_id, is_enabled, config, installed_at, updated_at)
             VALUES (?, ?, 1, ?, ?, ?)""",
            (agent_id, app_id, config, now, now),
        )
        row = self._svc.query_one(
            "SELECT * FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        return self._row_to_record(row)

    def uninstall_app(self, agent_id: str, app_id: str) -> bool:
        existing = self._svc.query_one(
            "SELECT id FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        if existing is None:
            return False
        self._svc.execute(
            "DELETE FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        return True

    def enable_app(self, agent_id: str, app_id: str) -> Optional[AgentAppRecord]:
        existing = self._svc.query_one(
            "SELECT id FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        if existing is None:
            return None
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            "UPDATE agent_apps SET is_enabled = 1, updated_at = ? WHERE agent_id = ? AND app_id = ?",
            (now, agent_id, app_id),
        )
        return self.get_agent_app(agent_id, app_id)

    def disable_app(self, agent_id: str, app_id: str) -> Optional[AgentAppRecord]:
        existing = self._svc.query_one(
            "SELECT id FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        if existing is None:
            return None
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            "UPDATE agent_apps SET is_enabled = 0, updated_at = ? WHERE agent_id = ? AND app_id = ?",
            (now, agent_id, app_id),
        )
        return self.get_agent_app(agent_id, app_id)

    def get_agent_app(self, agent_id: str, app_id: str) -> Optional[AgentAppRecord]:
        row = self._svc.query_one(
            "SELECT * FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        if row is None:
            return None
        return self._row_to_record(row)

    def list_agent_apps(self, agent_id: str) -> list[AgentAppRecord]:
        rows = self._svc.query(
            "SELECT * FROM agent_apps WHERE agent_id = ? ORDER BY app_id",
            (agent_id,),
        )
        return [self._row_to_record(r) for r in rows]

    def batch_list_agent_apps(self, agent_ids: list[str]) -> dict[str, list[AgentAppRecord]]:
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            f"SELECT * FROM agent_apps WHERE agent_id IN ({placeholders}) ORDER BY app_id",
            agent_ids,
        )
        grouped: dict[str, list] = {aid: [] for aid in agent_ids}
        for r in rows:
            aid = r["agent_id"]
            if aid in grouped:
                grouped[aid].append(self._row_to_record(r))
        return grouped

    def list_enabled_agent_apps(self, agent_id: str) -> list[AgentAppRecord]:
        rows = self._svc.query(
            "SELECT * FROM agent_apps WHERE agent_id = ? AND is_enabled = 1 ORDER BY app_id",
            (agent_id,),
        )
        return [self._row_to_record(r) for r in rows]

    def list_enabled_agent_app_ids(self, agent_id: str) -> list[str]:
        """Return only enabled app ids for an agent (issue #462).

        The ``__list_apps__`` tab rebuilds every turn and only ever reads
        ``app_id`` — skip the full ``config`` column and record decoding.
        """
        rows = self._svc.query(
            "SELECT app_id FROM agent_apps WHERE agent_id = ? AND is_enabled = 1 ORDER BY app_id",
            (agent_id,),
        )
        return [str(r["app_id"]) for r in rows]

    def set_app_config(self, agent_id: str, app_id: str, config: str) -> Optional[AgentAppRecord]:
        existing = self._svc.query_one(
            "SELECT id FROM agent_apps WHERE agent_id = ? AND app_id = ?",
            (agent_id, app_id),
        )
        if existing is None:
            return None
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            "UPDATE agent_apps SET config = ?, updated_at = ? WHERE agent_id = ? AND app_id = ?",
            (config, now, agent_id, app_id),
        )
        return self.get_agent_app(agent_id, app_id)

    def uninstall_all_for_agent(self, agent_id: str) -> int:
        self._svc.execute(
            "DELETE FROM agent_apps WHERE agent_id = ?",
            (agent_id,),
        )
        return self._svc.changes if hasattr(self._svc, 'changes') else 0

    def _row_to_record(self, row) -> AgentAppRecord:
        return AgentAppRecord(
            id=row["id"],
            agent_id=row["agent_id"],
            app_id=row["app_id"],
            is_enabled=bool(row["is_enabled"]),
            config=row["config"],
            installed_at=row["installed_at"],
            updated_at=row["updated_at"],
        )
