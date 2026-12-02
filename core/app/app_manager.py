from __future__ import annotations

import datetime
import hashlib
import importlib.util
import json
import logging
import secrets
import string
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from secure_db_service import SecureDbService
from apps_service import AppRegistry, AppRecord, AgentAppManager
from apps_service.source_guard import source_file_import_error

logger = logging.getLogger(__name__)


# Lazy module-level cache for the tokenizer (issue #024). `cl100k_base` is
# constant for the process lifetime, but context rebuilds call _count_tokens
# (1-2x per turn) and used to re-import tiktoken + re-fetch the encoding each
# time. Cache both the encoder and the "unavailable" result so the repeated
# import/lookup work is paid only once. Token counts and fallback are unchanged.
_TIKTOKEN_ENCODING = None
_TIKTOKEN_AVAILABLE = True


def _get_tiktoken_encoding():
    """Return the cached cl100k_base encoder, or None when tiktoken is absent."""
    global _TIKTOKEN_ENCODING, _TIKTOKEN_AVAILABLE
    if _TIKTOKEN_ENCODING is None and _TIKTOKEN_AVAILABLE:
        try:
            import tiktoken
            _TIKTOKEN_ENCODING = tiktoken.get_encoding("cl100k_base")
        except ImportError:
            _TIKTOKEN_AVAILABLE = False
    return _TIKTOKEN_ENCODING


def _count_tokens(text: str) -> int:
    enc = _get_tiktoken_encoding()
    if enc is not None:
        return len(enc.encode(text))
    return len(text) // 4


_CIRCULAR_REF_MARKER = "<circular reference>"

# Issue #041: soft per-turn assembled-context budget. When the joined tab
# interfaces exceed this many characters, the largest non-persistent (app) tab
# bodies are collapsed *ephemerally* at assembly time — stored interface_text
# is never written, so a human re-opening/re-executing a tab sees full text
# again and future turns pay nothing extra. Generous default keeps ordinary
# sessions byte-for-byte unchanged; tune via AppTabManager.context_char_budget.
_DEFAULT_CONTEXT_CHAR_BUDGET = 32000
_CONTEXT_COMPACT_MARKER = "[compacted: {n} chars hidden]"


def _compact_tab_section(text: str) -> str:
    """Collapse a tab section to its header line + a compacted marker (#041).

    The header keeps ``[tab N]`` and the app label/tab id; only the body is
    hidden. Returns the original text untouched when there is nothing to drop.
    Issue #568: never inflate — a short body whose marker would be longer
    than the text itself is left alone, so compaction is monotonic.
    """
    header, sep, body = text.partition("\n")
    if not sep or not body:
        return text
    replacement = f"{header}\n  {_CONTEXT_COMPACT_MARKER.format(n=len(body))}"
    if len(replacement) >= len(text):
        return text
    return replacement


# Issue #242: ``tab_label`` is model-controlled via the brace-parsed open
# command, yet it is embedded in the tab header that is rendered on *every*
# context rebuild. Unlike an oversized body, the header survives #041
# compaction verbatim, so an unbounded label is an unbounded per-turn token
# cost. Bound it at the shared open_app choke point (before persisting) and
# again at render time, so labels already stored in agent_open_apps cannot
# bypass the cap. apps/_lib/ is gate-owned, so this lives in frozen core.
_MAX_TAB_LABEL_CHARS = 120
_TAB_LABEL_TRUNCATION_SUFFIX = "... [truncated]"


# Issue #259: a model can open tabs without limit, and the #041 budget only
# collapses bodies — every tab keeps a header, so the assembled context has an
# O(N) floor the budget can never bring back under. Bound ephemeral app tabs
# per agent at the single open_app choke point (runner, simulator and
# app-emitted _open_tabs share it; both dispatch paths surface ValueError as
# an observable error). System tabs (__note__, persistent tiers) are exempt:
# notes are bounded by lifetime + render cap (#258), persistent tiers are
# singletons.
_MAX_EPHEMERAL_TABS_PER_AGENT = 200
# Issue #364: hard ceiling on serialized open params. Handlers render
# params["result"] bodies, so an uncapped forged body would persist past every
# execute-time cap and be re-sent every turn.
_MAX_OPEN_PARAMS_BYTES = 32 * 1024
# Issue #258: bound the number of per-note tabs rendered per rebuild; the rest
# collapse into a single marker so the memory tier cannot defeat the budget.
_MAX_NOTE_TABS_PER_CONTEXT = 25
_NOTE_TABS_HIDDEN_MARKER = "[+{n} more notes — execute list_notes to view]"
# Issue #259: when headers alone exceed the budget, whole low-priority
# sections are dropped behind one marker so the budget is never defeated.
_HIDDEN_TABS_MARKER = "[+{n} tabs hidden by context budget — reopen to view]"


def _cap_tab_label(tab_label):
    """Return ``tab_label`` with a bounded rendered length (#242)."""
    # Issue #485: a non-string label is model-controlled input that used to
    # reach the SQLite bind in open_app and raise ProgrammingError. Coerce
    # here — the single choke point shared by the runner, the simulator and
    # app-emitted _open_tabs — so no caller can crash the turn. None (label
    # omitted) still passes through as NULL.
    if tab_label is None:
        return None
    if not isinstance(tab_label, str):
        return ""
    if len(tab_label) <= _MAX_TAB_LABEL_CHARS:
        return tab_label
    keep = _MAX_TAB_LABEL_CHARS - len(_TAB_LABEL_TRUNCATION_SUFFIX)
    return tab_label[:keep] + _TAB_LABEL_TRUNCATION_SUFFIX


def _json_persist_safe(value, _seen=None):
    """Return a JSON-serializable, cycle-free copy of app-supplied tab params.

    Some app execute() results embed the live result dict inside their own
    ``_update_tabs`` payload (issue #097). ``json.dumps`` rejects such cycles
    with ``ValueError: Circular reference detected``, which aborts the whole
    agent/simulator turn. Both harnesses funnel tab params through this module,
    so breaking cycles here keeps every app observable instead of crashing.
    A reference back to an ancestor is replaced with a short marker; other
    non-serializable values are coerced to strings. Working apps (which already
    store a cycle-free copy) are unaffected.
    """
    if _seen is None:
        _seen = frozenset()
    if isinstance(value, dict):
        oid = id(value)
        if oid in _seen:
            return _CIRCULAR_REF_MARKER
        seen = _seen | {oid}
        return {str(k): _json_persist_safe(v, seen) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        oid = id(value)
        if oid in _seen:
            return _CIRCULAR_REF_MARKER
        seen = _seen | {oid}
        return [_json_persist_safe(v, seen) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


def generate_tab_id() -> str:
    chars = string.ascii_lowercase + string.digits
    # Issue #487: CSPRNG draw (was random.choices — guessable). Same alphabet/length.
    return ''.join(secrets.choice(chars) for _ in range(6))


class AppRecordStore:
    """Agent-scoped JSON record store for app-owned state (issues #133/#134).

    Apps such as ``cron_job`` and ``notify`` keep their own small tables. Rather
    than handing a handler the private ``ctx._agent_app_mgr._svc`` handle (and
    letting it hardcode SQL against core DB internals), core owns this one
    generic table and exposes only record-level operations. Every read/write is
    scoped by ``agent_id`` *and* ``app_id``, so one app can never touch another's
    state. Handlers stay extension-only: they import just ``AppHandler`` and
    call ``ctx.app_store(agent_id, app_id)``.
    """
    def __init__(self, svc, agent_id: str, app_id: str):
        self._svc = svc
        self._agent_id = agent_id
        self._app_id = app_id
        self._init_db()

    def _init_db(self) -> None:
        self._svc.execute_script_once("agent_app_records", """
            CREATE TABLE IF NOT EXISTS agent_app_records (
                agent_id   TEXT NOT NULL,
                app_id     TEXT NOT NULL,
                record_id  TEXT NOT NULL,
                data       TEXT NOT NULL,
                created_at TEXT DEFAULT (datetime('now')),
                PRIMARY KEY (agent_id, app_id, record_id)
            );
            CREATE INDEX IF NOT EXISTS idx_agent_app_records_scope
                ON agent_app_records(agent_id, app_id, created_at);
        """)

    def _rows(self):
        return self._svc.query(
            "SELECT record_id, data FROM agent_app_records "
            "WHERE agent_id = ? AND app_id = ? ORDER BY created_at, record_id",
            (self._agent_id, self._app_id),
        )

    def list_ids(self) -> list[str]:
        """Return record ids without transferring bodies (issue #302).

        Lets apps prune orphaned per-tab records with one light query
        instead of materializing every stored dataset via :meth:`all`.
        """
        rows = self._svc.query(
            "SELECT record_id FROM agent_app_records "
            "WHERE agent_id = ? AND app_id = ? ORDER BY created_at, record_id",
            (self._agent_id, self._app_id),
        )
        return [str(r["record_id"]) for r in rows]

    def all(self) -> list[dict]:
        records = []
        for row in self._rows():
            try:
                records.append(json.loads(row["data"]))
            except (json.JSONDecodeError, TypeError):
                continue
        return records

    def get(self, record_id: str) -> Optional[dict]:
        row = self._svc.query_one(
            "SELECT data FROM agent_app_records "
            "WHERE agent_id = ? AND app_id = ? AND record_id = ?",
            (self._agent_id, self._app_id, record_id),
        )
        if row is None:
            return None
        try:
            return json.loads(row["data"])
        except (json.JSONDecodeError, TypeError):
            return None

    def put(self, record_id: str, data: dict) -> None:
        self._svc.execute(
            "INSERT INTO agent_app_records (agent_id, app_id, record_id, data) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(agent_id, app_id, record_id) "
            "DO UPDATE SET data = excluded.data",
            (self._agent_id, self._app_id, str(record_id), json.dumps(data)),
        )

    def delete(self, record_id: str) -> bool:
        cur = self._svc.execute(
            "DELETE FROM agent_app_records "
            "WHERE agent_id = ? AND app_id = ? AND record_id = ?",
            (self._agent_id, self._app_id, record_id),
        )
        return int(getattr(cur, "rowcount", 0) or 0) > 0

    def clear(self) -> int:
        cur = self._svc.execute(
            "DELETE FROM agent_app_records WHERE agent_id = ? AND app_id = ?",
            (self._agent_id, self._app_id),
        )
        return int(getattr(cur, "rowcount", 0) or 0)


class AppHandlerContext:
    """Lightweight context passed to every app handler for controlled service access."""
    def __init__(self, agent_app_mgr: Optional[AgentAppManager] = None,
                 app_tab_mgr: Optional["AppTabManager"] = None):
        self._agent_app_mgr = agent_app_mgr
        # Issue #163: the authoritative read path for an app's own tab state.
        # Handlers must never reach into ``_agent_app_mgr._svc`` with hardcoded
        # SQL against the frozen ``agent_open_apps`` table; they call this
        # accessor instead.
        self._app_tab_mgr = app_tab_mgr

    def get_app_config(self, agent_id: str, app_id: str) -> Optional[dict]:
        if self._agent_app_mgr is None:
            return None
        record = self._agent_app_mgr.get_agent_app(agent_id, app_id)
        if record is None or not record.config:
            return None
        try:
            return json.loads(record.config)
        except (json.JSONDecodeError, TypeError):
            return None

    def list_open_tabs(self, agent_id: str,
                       max_tabs: Optional[int] = None,
                       include_interface: bool = False,
                       interface_preview_chars: int = 0) -> list[dict]:
        """Read-only, agent-scoped view of the agent's open tabs (issue #163).

        Delegates to the canonical ``AppTabManager.list_open_apps`` so apps get
        their own tab state without embedding frozen-core SQL or touching a
        private ``_svc`` handle. Returns plain dicts with the same field names
        as ``AgentOpenAppRecord``; callers already accept dict-or-record rows.

        Issue #291: the full stored render is omitted by default — 30 of 32
        callers only read ``app_id``/``tab_label``/``params`` and discarded
        the copied body. Pass ``include_interface=True`` for the legacy
        byte-identical shape; otherwise each row carries the cheap
        ``interface_chars`` length, plus ``interface_preview`` (first N
        chars) when ``interface_preview_chars`` is set.
        """
        if not agent_id or self._app_tab_mgr is None:
            return []
        records = self._app_tab_mgr.list_open_apps(agent_id)
        if max_tabs is not None:
            records = records[:max_tabs]
        out = []
        for rec in records:
            text = rec.interface_text or ""
            if not text and not rec.is_persistent:
                # Issue #323: ephemeral tabs durably store NULL (#075) and
                # render on demand during context assembly — but this
                # sanctioned read path returned the raw NULL, so audit apps
                # saw a false empty world. Render on read through the same
                # cache-only path (no DB write); a failed render keeps "".
                try:
                    text = self._app_tab_mgr.refresh_interface(
                        rec.id, agent_id, record=rec) or ""
                except Exception:
                    text = ""
            row = {
                "id": rec.id or "",
                "agent_id": rec.agent_id or "",
                "app_id": rec.app_id or "",
                "tab_label": rec.tab_label or "",
                "params": rec.params or "",
                "is_persistent": bool(rec.is_persistent),
                "opened_at": rec.opened_at or "",
                "updated_at": rec.updated_at or "",
            }
            if include_interface:
                row["interface_text"] = text
            else:
                row["interface_chars"] = len(text)
                if interface_preview_chars > 0:
                    row["interface_preview"] = text[:interface_preview_chars]
            out.append(row)
        return out

    def find_open_tab(self, agent_id: str, app_id: str,
                      tab_label: Optional[str] = None) -> Optional[dict]:
        """Precise labeled-tab read through the manager (issue #537).

        Unlike the capped ``list_open_tabs`` prefix scan, this finds the tab
        no matter how many tabs the agent has open — so a labeled execute
        never falls back to another tab's global state. Read-only.
        """
        if not agent_id or self._app_tab_mgr is None:
            return None
        try:
            finder = getattr(self._app_tab_mgr, "find_open_tab", None)
            rec = finder(agent_id, app_id, tab_label) if callable(finder) else None
        except Exception:
            return None
        if rec is None:
            return None
        return {
            "id": rec.id or "",
            "agent_id": rec.agent_id or "",
            "app_id": rec.app_id or "",
            "tab_label": rec.tab_label or "",
            "params": rec.params or "",
            "interface_text": rec.interface_text or "",
            "is_persistent": bool(rec.is_persistent),
            "opened_at": rec.opened_at or "",
            "updated_at": rec.updated_at or "",
        }

    def app_store(self, agent_id: str, app_id: str) -> Optional[AppRecordStore]:
        """Return the agent+app-scoped record store, or None if no DB handle.

        Issues #133/#134: `cron_job` and `notify` use this instead of duck-typing
        ``ctx._agent_app_mgr._svc`` and embedding SQL against core table names.
        """
        svc = getattr(self._agent_app_mgr, "_svc", None) if self._agent_app_mgr is not None else None
        if not agent_id or svc is None:
            return None
        return AppRecordStore(svc, agent_id, app_id)

    def get_memory_tiers(self, agent_id: str, tier: str,
                         limit: Optional[int] = None) -> list[tuple[str, str, str]]:
        """Read one built-in memory tier through the authoritative core services.

        Issue #134: `memory_search` used to reimplement notes/diary/past_actions
        reads as raw SQL against frozen core tables. This delegate keeps table
        names, sort order and expiry rules in core. Returns rows of
        ``(label, searchable_text, created_at)`` — the exact shape the app's
        search loop already consumes.
        """
        svc = getattr(self._agent_app_mgr, "_svc", None) if self._agent_app_mgr is not None else None
        if not agent_id or svc is None or tier not in ("notes", "diary", "past_actions"):
            return []

        if tier == "notes":
            from core.notes.notes_handler import NotesManager
            rows = list(NotesManager(svc).list_notes(agent_id))
            rows.sort(key=lambda r: str(r["created_at"] or ""), reverse=True)
            if limit is not None:
                rows = rows[:limit]
            return [
                (str(r["title"] or "untitled"),
                 f"{str(r['title'] or 'untitled')}\n{r['content'] or ''}",
                 str(r["created_at"] or ""))
                for r in rows
            ]

        if tier == "diary":
            from core.diary.diary_service import DiaryService
            entries = DiaryService(svc).list_entries(agent_id)
            if limit is not None:
                entries = entries[:limit]
            return [
                (str(e.date or ""), str(e.content or ""), str(e.created_at or ""))
                for e in entries
            ]

        from core.past_action.past_actions import PastActionsService
        records = PastActionsService(svc).get_recent_actions(agent_id, max_count=limit or 500)
        # get_recent_actions returns oldest→newest inside the most-recent window;
        # the app's legacy read was newest-first, so flip it back before capping.
        records = list(reversed(records))
        if limit is not None:
            records = records[:limit]
        return [
            # Issue #423: the label shows the app id (matching the
            # __past_actions__ renderer), so the searchable text must carry it
            # too — otherwise a displayed tag can never match a query.
            (f"{str(r.role or '').upper()}" + (f" [{r.app_id}]" if r.app_id else ""),
             f"{r.summary or ''}\n{r.content or ''}\n{r.app_id or ''}",
             str(r.created_at or ""))
            for r in records
        ]

    # --- Authoritative alarm/clock accessors (issue #123) -----------------
    # Apps such as `reminder` previously reached into
    # ``ctx._agent_app_mgr._svc`` and reimplemented AlarmService in raw SQL on
    # the frozen `agent_alarms` table. These delegates keep that private handle
    # inside core and route apps through the real core services instead.

    def _alarm_services(self):
        """Return the authoritative (TimeService, AlarmService) pair.

        Build them fresh from the agent-scoped DB handle on each call:
        TimeService caches its config at construction, and harnesses advance
        simulated time via ``TimeService.set_config`` (which updates both the
        in-memory config and the ``time_config`` table). A cached instance
        here would silently go stale, so freshness is deliberate. Private
        ``_svc`` access lives only in core, never in an app handler.
        """
        try:
            from core.time.time_service import TimeService
            from core.time.alarm_service import AlarmService
        except ImportError:
            return None, None
        svc = getattr(self._agent_app_mgr, "_svc", None) if self._agent_app_mgr is not None else None
        if svc is None:
            return None, None
        time_svc = TimeService(svc)
        return time_svc, AlarmService(svc, time_svc)

    def agent_now(self) -> Optional[datetime.datetime]:
        """Current agent time from the authoritative TimeService."""
        time_svc, _ = self._alarm_services()
        return time_svc.now() if time_svc is not None else None

    def set_alarm(self, agent_id: str, alarm_time: str, message: str = "",
                  time_type: str = "agent") -> Optional[str]:
        """Create a one-shot alarm via the authoritative AlarmService."""
        _, alarm_svc = self._alarm_services()
        if alarm_svc is None:
            return None
        return alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)

    def list_alarms(self, agent_id: str) -> list[dict]:
        _, alarm_svc = self._alarm_services()
        return alarm_svc.list_alarms(agent_id) if alarm_svc is not None else []

    def get_pending_alarms(self, agent_id: str,
                           limit: Optional[int] = None) -> list[dict]:
        _, alarm_svc = self._alarm_services()
        if alarm_svc is None:
            return []
        return alarm_svc.get_pending_alarms(agent_id, limit)

    def get_triggered_alarms(self, agent_id: str) -> list[dict]:
        _, alarm_svc = self._alarm_services()
        return alarm_svc.get_triggered_alarms(agent_id) if alarm_svc is not None else []

    def check_due_alarms(self, agent_id: str) -> list[dict]:
        """Fire newly-due alarms with the authoritative AlarmService semantics."""
        _, alarm_svc = self._alarm_services()
        return alarm_svc.check_alarms(agent_id) if alarm_svc is not None else []

    def check_due_tagged_alarms(self, agent_id: str, tag_prefix: str) -> list[dict]:
        """Fire only due alarms carrying ``tag_prefix`` (issue #324).

        An app's periodic check must not consume other apps' (or bare) alarms
        as a side effect; those stay fresh for their own dispatch path.
        """
        _, alarm_svc = self._alarm_services()
        return alarm_svc.check_tagged_alarms(agent_id, tag_prefix) if alarm_svc is not None else []

    def cancel_alarm(self, alarm_id: str, agent_id: str) -> bool:
        _, alarm_svc = self._alarm_services()
        return alarm_svc.cancel_alarm(alarm_id, agent_id) if alarm_svc is not None else False

    def acknowledge_alarm(self, alarm_id: str, agent_id: str) -> bool:
        """Delete an alarm regardless of triggered state (issue #328).

        ``cancel_alarm`` only matches pending (``triggered = 0``) rows, so a
        cron mirror that already fired can never be removed through it —
        re-arm then leaks a phantom row per fire. Acknowledgement deletes by
        id without the triggered guard, which is the correct cleanup for a
        mirror the app itself owns.
        """
        _, alarm_svc = self._alarm_services()
        return alarm_svc.acknowledge_alarm(alarm_id, agent_id) if alarm_svc is not None else False


class AppHandler:
    def __init__(self, context: Optional[AppHandlerContext] = None):
        self._context = context or AppHandlerContext()

    @property
    def ctx(self) -> AppHandlerContext:
        return self._context

    @staticmethod
    def get_config_schema() -> list[dict]:
        return []

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        raise NotImplementedError

    def execute(self, params: dict) -> dict:
        raise NotImplementedError

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary")


@dataclass
class AgentOpenAppRecord:
    id: Optional[str] = None
    agent_id: str = ""
    app_id: str = ""
    tab_label: Optional[str] = None
    params: Optional[str] = None
    interface_text: Optional[str] = None
    is_persistent: bool = False
    opened_at: Optional[str] = None
    updated_at: Optional[str] = None


class AppTabManager:
    _INTERFACE_CACHE_MAX_ENTRIES = 256
    _INTERFACE_CACHE_MAX_CHARS = 16_384

    def __init__(self, svc: SecureDbService, app_registry: AppRegistry, agent_app_mgr: Optional[AgentAppManager] = None, context_char_budget: Optional[int] = None):
        self._svc = svc
        self._app_registry = app_registry
        self._agent_app_mgr = agent_app_mgr
        # Issue #041: configurable soft assembled-context budget (characters).
        self.context_char_budget = (
            _DEFAULT_CONTEXT_CHAR_BUDGET if context_char_budget is None else context_char_budget
        )
        self._handlers: dict[str, AppHandler] = {}
        # Per-turn cache of tab_id -> (render input key, rendered text) (issue
        # #018). Cleared at every turn boundary (advance_turn) so system tabs
        # whose interfaces read live service state (clock, notes, diary, apps,
        # ...) keep updating; within a turn it avoids re-running handlers. The
        # cached text is authoritative only for ephemeral tabs (issue #075),
        # whose interface is derived on demand rather than durably stored —
        # persistent tabs keep their rendered text in the DB and leave the text
        # slot here as None so a fresh record is always read from storage.
        self._interface_cache: OrderedDict[str, tuple[str | None, str | None]] = OrderedDict()
        self._interface_cache_lock = threading.Lock()
        self._init_db()

    def _cache_interface(self, tab_id: str, render_key: str | None, text: str | None) -> None:
        with self._interface_cache_lock:
            if text is not None and len(text) > self._INTERFACE_CACHE_MAX_CHARS:
                self._interface_cache.pop(tab_id, None)
                return
            self._interface_cache[tab_id] = (render_key, text)
            self._interface_cache.move_to_end(tab_id)
            if len(self._interface_cache) > self._INTERFACE_CACHE_MAX_ENTRIES:
                self._interface_cache.popitem(last=False)

    def register_handler(self, app_id: str, handler: AppHandler) -> None:
        self._handlers[app_id] = handler

    def scan_app_handlers(self, apps_dir: str) -> None:
        apps_path = Path(apps_dir)
        if not apps_path.is_dir():
            return

        for entry in sorted(apps_path.iterdir()):
            if not entry.is_dir():
                continue
            app_id = entry.name
            if self._is_system_app(app_id):
                continue

            handler_path = entry / "handler.py"
            if not handler_path.exists():
                continue

            # Issue #288: never exec_module a symlink-redirected or out-of-root
            # source. The write-side deny-list (apps/_lib/path_guard.py) stops
            # apps from planting `apps/<id>/handler.py`; this is the matching
            # import-boundary check for anything planted before that shipped.
            import_error = source_file_import_error(apps_path, entry, "handler.py")
            if import_error:
                logger.warning(
                    "Refusing to import handler for app directory %r: %s",
                    app_id, import_error,
                )
                continue

            try:
                spec = importlib.util.spec_from_file_location(
                    f"{app_id}.handler", str(handler_path)
                )
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)

                handler_class = None
                for name in dir(module):
                    obj = getattr(module, name)
                    if isinstance(obj, type) and issubclass(obj, AppHandler) and obj is not AppHandler:
                        handler_class = obj
                        break

                if handler_class is not None:
                    ctx = AppHandlerContext(
                        agent_app_mgr=self._agent_app_mgr, app_tab_mgr=self
                    )
                    try:
                        handler_instance = handler_class(context=ctx)
                    except TypeError:
                        handler_instance = handler_class()
                    self.register_handler(app_id, handler_instance)
                    logger.info("Auto-registered handler for app '%s' from %s", app_id, handler_path)
                else:
                    logger.warning("No AppHandler subclass found in %s", handler_path)
            except Exception:
                logger.error("Failed to load handler from %s", handler_path, exc_info=True)

    def _init_db(self) -> None:
        # Issue #523: once-guarded like the CREATE above — the ADD COLUMN is
        # a migration for pre-existing DBs, so it runs exactly when the
        # table script runs (first construction per service instance).
        if self._svc.execute_script_once("agent_open_apps", """
            CREATE TABLE IF NOT EXISTS agent_open_apps (
                id              TEXT PRIMARY KEY,
                agent_id        TEXT NOT NULL,
                app_id          TEXT NOT NULL,
                tab_label       TEXT,
                params          TEXT,
                interface_text  TEXT,
                is_persistent   INTEGER DEFAULT 0,
                opened_at       TEXT DEFAULT (datetime('now')),
                updated_at      TEXT DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_agent_open_apps_agent
                ON agent_open_apps(agent_id);
        """):
            try:
                self._svc.execute(
                    "ALTER TABLE agent_open_apps ADD COLUMN is_persistent INTEGER DEFAULT 0"
                )
            except Exception:
                logger.info("Column is_persistent already exists or could not be added", exc_info=True)

    def _ensure_unique_tab_id(self) -> str:
        for _ in range(100):
            tid = generate_tab_id()
            existing = self._svc.query_one(
                "SELECT id FROM agent_open_apps WHERE id = ?", (tid,)
            )
            if not existing:
                return tid
        raise RuntimeError("Failed to generate unique tab ID")

    def _get_params_dict(self, params: Optional[str]) -> dict:
        if not params:
            return {}
        try:
            return json.loads(params) if isinstance(params, str) else params
        except (json.JSONDecodeError, TypeError):
            return {}

    def _generate_interface(
        self,
        app_id: str,
        params: dict,
        tab_label: Optional[str] = None,
        app_record: Optional[AppRecord] = None,
        tab_id: Optional[str] = None,
        is_persistent: bool = False,
    ) -> str:
        # #242: cap at render time too, so labels persisted by an older build
        # (or written directly to agent_open_apps) cannot re-open the hole.
        tab_label = _cap_tab_label(tab_label)
        handler = self._handlers.get(app_id)
        interface = ""
        if handler is not None:
            interface = handler.generate_interface(params, tab_label=tab_label)
        elif app_record is not None:
            icon = app_record.icon or "\u25c6"
            label = f" ({tab_label})" if tab_label else ""
            lines = [
                f"[{app_record.app_id}]{label}",
            ]
            if app_record.description:
                lines.append("")
                lines.append(f"  {app_record.description}")
            interface = "\n".join(lines)

        if tab_id and not is_persistent:
            close_tag = f'{{close_tab:"{tab_id}"}}'
            idx = interface.find('\n')
            if idx == -1:
                interface = f"{interface} {close_tag}"
            else:
                interface = f"{interface[:idx]} {close_tag}{interface[idx:]}"

        return interface

    def _interface_render_key(self, record: AgentOpenAppRecord) -> str:
        """Fingerprint of everything that feeds ``generate_interface`` for a tab.

        Used to skip regeneration + persistence of an unchanged tab interface
        within a single agent turn (issue #018). Live service state (clock,
        alarms, notes, diary, installed apps, past actions, ...) is not
        representable in a param key, so the cache is cleared at every turn
        boundary in ``advance_turn`` to keep those dynamic tabs observable.
        """
        handler = self._handlers.get(record.app_id)
        handler_token = id(handler) if handler is not None else None
        app_token = None
        if not self._is_system_app(record.app_id):
            app_record = self._app_registry.get_app(record.app_id)
            if app_record is not None:
                app_token = (
                    app_record.app_id,
                    app_record.name,
                    app_record.description,
                    app_record.icon,
                )
        payload = {
            "app_id": record.app_id,
            "tab_label": record.tab_label,
            "tab_id": record.id,
            "is_persistent": bool(record.is_persistent),
            "params": self._get_params_dict(record.params),
            "handler": handler_token,
            "app": app_token,
        }
        raw = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _is_system_app(self, app_id: str) -> bool:
        return app_id.startswith("__")

    def open_app(
        self,
        agent_id: str,
        app_id: str,
        tab_label: Optional[str] = None,
        params: Optional[dict] = None,
        is_persistent: bool = False,
    ) -> tuple[str, str]:
        is_system = self._is_system_app(app_id)

        if is_system:
            app_record = None
        else:
            app_record = self._app_registry.get_app(app_id)
            if app_record is None:
                raise ValueError(f"App '{app_id}' not found in registry")
            # #034: opening a tab is the first half of the open->execute loop
            # and exposes live interface state, so enforce the same per-agent
            # install/enable policy the execute path already applies. This is
            # the single choke point for every caller (runner, simulator and
            # app-emitted _open_tabs). Contexts without an agent_app_mgr have
            # no policy to enforce and keep the legacy open behavior.
            if self._agent_app_mgr is not None:
                agent_app = self._agent_app_mgr.get_agent_app(agent_id, app_id)
                if agent_app is None:
                    raise ValueError(
                        f"App '{app_id}' is not installed for agent {agent_id}"
                    )
                if not agent_app.is_enabled:
                    raise ValueError(
                        f"App '{app_id}' is disabled for agent {agent_id}"
                    )

        tab_id = self._ensure_unique_tab_id()
        # #242: this is the single choke point shared by the runner, simulator
        # and app-emitted _open_tabs. Cap before generating + persisting so the
        # stored label and the rendered header are both bounded.
        tab_label = _cap_tab_label(tab_label)
        # Issue #476: (app_id, tab_label) is the only key _update_tabs and the
        # execute path resolve by, so a second tab with the same label makes
        # every later update land on the older tab while the newer one silently
        # goes stale. Reject the duplicate at this single choke point with an
        # observable ValueError (both dispatch paths already surface it).
        # System tabs (``__*__``) are manager-owned — e.g. two notes may share
        # a title — and label-less tabs carry no key to collide on, so both
        # stay allowed and keep first-match resolution.
        if not is_system and tab_label:
            dup = self._find_tab_by_app_and_label(agent_id, app_id, tab_label)
            if dup is not None:
                raise ValueError(
                    f"Tab '{tab_label}' for app '{app_id}' is already open "
                    f"(tab {dup.id}); close it or reuse it instead of opening a duplicate"
                )
        if not is_persistent and not is_system:
            # Issue #259: refuse unbounded ephemeral tab growth with an
            # observable error instead of letting headers defeat the budget.
            row = self._svc.query_one(
                "SELECT COUNT(*) AS n FROM agent_open_apps "
                "WHERE agent_id = ? AND is_persistent = 0 "
                "AND substr(app_id, 1, 2) != '__'",
                (agent_id,),
            )
            if row is not None and int(row["n"]) >= _MAX_EPHEMERAL_TABS_PER_AGENT:
                raise ValueError(
                    f"Too many open tabs for agent {agent_id} "
                    f"(limit {_MAX_EPHEMERAL_TABS_PER_AGENT}); "
                    "close a tab before opening another"
                )
        # Issue #146: ``params`` can come from the model (open command,
        # app-emitted _open_tabs) or the simulator. Strip harness-owned keys
        # before stamping the trusted acting agent_id — the old ``setdefault``
        # let a forged agent_id / _app_config win, get persisted in tab params
        # and steer render-time data scoping in handlers. This is the single
        # choke point shared by runner, simulator and process_tab_operations.
        # Issue #364: also drop forged output-state keys (``result`` /
        # ``last_result``) — no legitimate open flow seeds them; execution
        # output is written via _update_tabs, never via open params.
        # Import lazily: core.agent.__init__ imports the runner, which imports
        # this module — a module-level import would close an import cycle.
        from core.agent.command_input import strip_open_forged_params

        params_dict = strip_open_forged_params(params)
        params_dict["agent_id"] = agent_id
        params_json = json.dumps(_json_persist_safe(params_dict))
        if len(params_json.encode("utf-8")) > _MAX_OPEN_PARAMS_BYTES:
            raise ValueError(
                f"Open params too large (limit {_MAX_OPEN_PARAMS_BYTES} bytes)"
            )

        interface = self._generate_interface(
            app_id, params_dict, tab_label=tab_label, app_record=app_record,
            tab_id=tab_id, is_persistent=is_persistent,
        )
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()

        # Issue #075: an ephemeral tab's interface is fully derivable from its
        # (app_id, tab_label, params) via the registered handler, so it does not
        # need durable storage. Persist NULL for it and render on demand in
        # refresh_interface; persistent/system tabs keep the stored text.
        stored_interface = interface if is_persistent else None
        self._svc.execute(
            """INSERT INTO agent_open_apps
                (id, agent_id, app_id, tab_label, params, interface_text,
                 is_persistent, opened_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (tab_id, agent_id, app_id, tab_label, params_json, stored_interface,
             int(is_persistent), now, now),
        )
        # Seed the render cache so the next context build this turn reuses the
        # interface we just generated instead of regenerating it. Ephemeral tabs
        # carry the text in the cache (it is not in the DB); persistent tabs keep
        # it in storage and leave the cache text slot empty.
        render_key = self._interface_render_key(
            AgentOpenAppRecord(
                id=tab_id,
                agent_id=agent_id,
                app_id=app_id,
                tab_label=tab_label,
                params=params_json,
                is_persistent=is_persistent,
            )
        )
        self._cache_interface(tab_id, render_key, None if is_persistent else interface)

        return tab_id, interface

    def close_tab(self, tab_id: str, agent_id: Optional[str] = None) -> bool:
        """Close a tab, optionally enforcing that it belongs to ``agent_id``.

        Both the existence check and the delete are scoped when ``agent_id`` is
        given, so a foreign/mistyped tab id reports "not found" and mutates
        nothing (issue #027).
        """
        if agent_id is None:
            existing = self._svc.query_one(
                "SELECT id, is_persistent FROM agent_open_apps WHERE id = ?", (tab_id,)
            )
        else:
            existing = self._svc.query_one(
                "SELECT id, is_persistent FROM agent_open_apps WHERE id = ? AND agent_id = ?",
                (tab_id, agent_id),
            )
        if existing is None:
            return False
        if existing["is_persistent"]:
            raise ValueError("Cannot close a persistent tab")
        if agent_id is None:
            self._svc.execute("DELETE FROM agent_open_apps WHERE id = ?", (tab_id,))
        else:
            self._svc.execute(
                "DELETE FROM agent_open_apps WHERE id = ? AND agent_id = ?",
                (tab_id, agent_id),
            )
        with self._interface_cache_lock:
            self._interface_cache.pop(tab_id, None)
        return True

    def close_tabs_by_app(self, agent_id: str, app_id: str) -> int:
        affected = [
            r["id"] for r in self._svc.query(
                "SELECT id FROM agent_open_apps WHERE agent_id = ? AND app_id = ? AND is_persistent = 0",
                (agent_id, app_id),
            )
        ]
        self._svc.execute(
            "DELETE FROM agent_open_apps WHERE agent_id = ? AND app_id = ? AND is_persistent = 0",
            (agent_id, app_id),
        )
        for tid in affected:
            with self._interface_cache_lock:
                self._interface_cache.pop(tid, None)
        return self._svc.changes if hasattr(self._svc, 'changes') else 0

    def close_all_tabs(self, agent_id: str) -> int:
        affected = [
            r["id"] for r in self._svc.query(
                "SELECT id FROM agent_open_apps WHERE agent_id = ? AND is_persistent = 0",
                (agent_id,),
            )
        ]
        self._svc.execute(
            "DELETE FROM agent_open_apps WHERE agent_id = ? AND is_persistent = 0",
            (agent_id,),
        )
        for tid in affected:
            with self._interface_cache_lock:
                self._interface_cache.pop(tid, None)
        return self._svc.changes if hasattr(self._svc, 'changes') else 0

    def list_open_apps(self, agent_id: str) -> list[AgentOpenAppRecord]:
        rows = self._svc.query(
            "SELECT * FROM agent_open_apps WHERE agent_id = ? ORDER BY opened_at",
            (agent_id,),
        )
        return [self._row_to_record(r) for r in rows]

    def batch_list_open_apps(self, agent_ids: list[str]) -> dict[str, list[AgentOpenAppRecord]]:
        if not agent_ids:
            return {}
        placeholders = ",".join("?" for _ in agent_ids)
        rows = self._svc.query(
            f"SELECT * FROM agent_open_apps WHERE agent_id IN ({placeholders}) ORDER BY opened_at",
            agent_ids,
        )
        grouped: dict[str, list] = {aid: [] for aid in agent_ids}
        for r in rows:
            aid = r["agent_id"]
            if aid in grouped:
                grouped[aid].append(self._row_to_record(r))
        return grouped

    def get_open_app(self, tab_id: str, agent_id: Optional[str] = None) -> Optional[AgentOpenAppRecord]:
        """Fetch a tab by id, optionally scoped to its owning agent.

        Passing ``agent_id`` enforces ownership at the query so one agent can
        never observe another agent's tab by id (issue #027). Omitting it keeps
        the legacy unscoped behaviour for internal/maintenance paths.
        """
        if agent_id is None:
            row = self._svc.query_one(
                "SELECT * FROM agent_open_apps WHERE id = ?", (tab_id,)
            )
        else:
            row = self._svc.query_one(
                "SELECT * FROM agent_open_apps WHERE id = ? AND agent_id = ?",
                (tab_id, agent_id),
            )
        if row is None:
            return None
        return self._row_to_record(row)

    _SYSTEM_PERSISTENT_APPS = ["__list_apps__", "__past_actions__", "__context_window__", "__notes__", "__diary__", "__time__"]

    def ensure_persistent_tabs(
        self,
        agent_id: str,
        max_past_actions: int = 15,
        show_context_window: bool = False,
        agent_can_change_max_past_actions: bool = False,
        show_notes: bool = True,
        show_diary: bool = True,
        show_time: bool = True,
    ) -> None:
        hidden = set()
        if not show_context_window:
            hidden.add("__context_window__")
        if not show_notes:
            hidden.add("__notes__")
        if not show_diary:
            hidden.add("__diary__")
        if not show_time:
            hidden.add("__time__")

        # Issue #536: the steady state has no hidden tabs to remove — check
        # existence first so the DELETE is skipped instead of no-op'ing
        # every build. One SELECT covers hidden + active; the active update
        # loop below reuses the same rows.
        all_sys = list(self._SYSTEM_PERSISTENT_APPS)
        sph = ",".join("?" for _ in all_sys)
        existing_rows = self._svc.query(
            "SELECT id, app_id, is_persistent, params FROM agent_open_apps "
            f"WHERE agent_id = ? AND app_id IN ({sph})",
            [agent_id] + all_sys,
        )
        existing_map = {r["app_id"]: r for r in existing_rows}
        to_delete = [a for a in hidden if a in existing_map]
        if to_delete:
            ph = ",".join("?" for _ in to_delete)
            self._svc.execute(
                f"DELETE FROM agent_open_apps WHERE agent_id = ? AND app_id IN ({ph})",
                [agent_id] + to_delete,
            )
            for a in to_delete:
                del existing_map[a]

        active_apps = [a for a in self._SYSTEM_PERSISTENT_APPS if a not in hidden]
        if not active_apps:
            return
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()

        for app_id in active_apps:
            existing = existing_map.get(app_id)
            if existing is not None:
                needs_update = False
                if not existing["is_persistent"]:
                    needs_update = True
                try:
                    stored = json.loads(existing["params"]) if existing["params"] else {}
                except (json.JSONDecodeError, TypeError):
                    stored = {}
                new_params = dict(stored)
                if app_id == "__list_apps__":
                    if new_params.get("agent_id") != agent_id:
                        new_params["agent_id"] = agent_id
                        needs_update = True
                if app_id == "__past_actions__":
                    if new_params.get("max_past_actions") != max_past_actions:
                        new_params["max_past_actions"] = max_past_actions
                        needs_update = True
                    # Compare-before-write: avoid an unconditional per-turn DB
                    # UPDATE when the stored value is already correct (issue #020).
                    if new_params.get("agent_can_change_max_past_actions") != agent_can_change_max_past_actions:
                        new_params["agent_can_change_max_past_actions"] = agent_can_change_max_past_actions
                        needs_update = True
                if app_id == "__notes__":
                    if new_params.get("agent_id") != agent_id:
                        new_params["agent_id"] = agent_id
                        needs_update = True
                if app_id == "__diary__":
                    if new_params.get("agent_id") != agent_id:
                        new_params["agent_id"] = agent_id
                        needs_update = True
                if app_id == "__time__":
                    if new_params.get("agent_id") != agent_id:
                        new_params["agent_id"] = agent_id
                        needs_update = True
                if needs_update:
                    self._svc.execute(
                        "UPDATE agent_open_apps SET is_persistent = 1, params = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(new_params), now, existing["id"]),
                    )
                    with self._interface_cache_lock:
                        self._interface_cache.pop(existing["id"], None)
                continue
            if app_id == "__list_apps__":
                self.open_app(agent_id, app_id, is_persistent=True, params={"agent_id": agent_id})
            elif app_id == "__past_actions__":
                self.open_app(
                    agent_id, app_id, is_persistent=True,
                    params={"agent_id": agent_id, "max_past_actions": max_past_actions, "agent_can_change_max_past_actions": agent_can_change_max_past_actions},
                )
            elif app_id == "__context_window__":
                self.open_app(
                    agent_id, app_id, is_persistent=True,
                    params={"used_tokens": 0, "max_tokens": 4096},
                )
            elif app_id == "__notes__":
                self.open_app(
                    agent_id, app_id, is_persistent=True,
                    params={"agent_id": agent_id},
                )
            elif app_id == "__diary__":
                self.open_app(
                    agent_id, app_id, is_persistent=True,
                    params={"agent_id": agent_id},
                )
            elif app_id == "__time__":
                self.open_app(
                    agent_id, app_id, is_persistent=True,
                    params={"agent_id": agent_id},
                )

    def process_tab_operations(self, result: dict, agent_id: str) -> tuple:
        # Issue #582: a buggy/third-party handler may return a non-dict
        # instead of raising (None/list/str). result.get(...) below would
        # raise AttributeError and abort the whole turn on both dispatch
        # paths. Both _do_execute paths already convert this to a bounded
        # error; this guard is defense in depth for any other caller.
        if not isinstance(result, dict):
            logger.warning(
                "Rejected app-emitted tab operations: result is not an object"
            )
            return (0, None)
        # Issue #507: a target tab that is not open is silently skipped below.
        # Count those drops so both dispatch paths can surface them instead of
        # reporting success with no effect. Issue #313: honor the documented
        # app-composition primitive ``_wait_seconds`` — read it once here with
        # the same finite-positive predicate the ``wait`` command uses
        # (is_positive_duration) so both dispatch paths schedule the same
        # pause. Returns (dropped_updates, wait_seconds); existing callers
        # that ignore the return are unaffected.
        from core.agent.command_input import is_positive_duration
        dropped = 0
        wait_seconds = is_positive_duration(result.get("_wait_seconds"))
        for tab_spec in result.get("_open_tabs", []):
            # Issue #566: mirror the _update_tabs entry guard (#260) — a
            # non-dict spec has no .get, and the try below catches only
            # ValueError, so without this the AttributeError aborts the
            # whole batch on both dispatch paths.
            if not isinstance(tab_spec, dict):
                logger.warning(
                    "Rejected app-emitted _open_tabs request: entry is not an object"
                )
                continue
            # #034: a model/app-emitted _open_tabs request may target an app
            # that is not installed or enabled for this agent. open_app now
            # rejects it with ValueError; skip that tab instead of letting an
            # unauthorized request abort the whole turn.
            try:
                self.open_app(
                    agent_id=agent_id,
                    app_id=tab_spec.get("app_id", ""),
                    tab_label=tab_spec.get("tab_label"),
                    params=tab_spec.get("params"),
                )
            except ValueError as e:
                logger.warning("Rejected app-emitted _open_tabs request: %s", e)
        for tab_spec in result.get("_update_tabs", []):
            # Issue #260: app-emitted update specs are untrusted model-influenced
            # data, exactly like the execute/open funnels (#107/#146). Validate
            # the entry here so one malformed spec cannot abort the batch, and
            # pass only a dict to update_tab_params.
            if not isinstance(tab_spec, dict):
                logger.warning(
                    "Rejected app-emitted _update_tabs request: entry is not an object"
                )
                continue
            params = tab_spec.get("params", {})
            if not isinstance(params, dict):
                logger.warning(
                    "Rejected app-emitted _update_tabs request: params is not an object"
                )
                continue
            existing = self._find_tab_by_app_and_label(
                agent_id,
                tab_spec.get("app_id", ""),
                tab_spec.get("tab_label"),
            )
            if existing is not None:
                # Defence in depth: update_tab_params drops the same harness
                # keys; re-stamp the trusted acting agent_id afterwards so a
                # legacy row or a forged key can never win. Only the harness
                # keys are removed here — app-owned underscore state such as
                # terminal's `_last_stdout` is part of the composition contract.
                from core.agent.command_input import RESERVED_ACTION_KEYS

                safe_params = {
                    key: value for key, value in params.items()
                    if not (isinstance(key, str) and key in RESERVED_ACTION_KEYS)
                }
                safe_params["agent_id"] = agent_id
                self.update_tab_params(existing.id, safe_params, agent_id=agent_id)
                # Re-query here: existing.params is stale after the update, so
                # the record shortcut (#269) must not be used on this path.
                self.refresh_interface(existing.id, agent_id=agent_id)
            else:
                # Issue #507: no target tab is open — do not silently discard
                # the update. Warn (bounded: one line per spec) and count it
                # so the dispatch paths report the drop observably.
                dropped += 1
                logger.warning(
                    "Dropped app-emitted _update_tabs request: no open tab for "
                    "app '%s' label '%s' (agent %s)",
                    tab_spec.get("app_id", ""), tab_spec.get("tab_label"), agent_id,
                )
        return (dropped, wait_seconds)

    def refresh_interface(self, tab_id: str, agent_id: Optional[str] = None,
                          record: Optional[AgentOpenAppRecord] = None) -> Optional[str]:
        # Issue #269: callers that already hold the record (refresh_interfaces,
        # process_tab_operations) pass it in to skip the per-tab re-query.
        # Ownership scoping is preserved because those records came from
        # list_open_apps(agent_id). A stale id (tab closed mid-pass) still
        # falls back to the query so the failure path is bounded.
        if record is None or record.id != tab_id:
            record = self.get_open_app(tab_id, agent_id=agent_id)
        if record is None:
            return None

        # Issue #531: the render key hashes the full tab params (which can
        # hold multi-KB datasets). System tabs can never score a hit (#217
        # bypass below), so skip the key for them entirely — they seed and
        # compare with None, which the bypass makes unreachable for hits.
        # Non-system tabs keep the exact key/seed/compare contract (#018).
        is_system = self._is_system_app(record.app_id)
        render_key = None
        if not is_system:
            render_key = self._interface_render_key(record)
        cached = self._interface_cache.get(tab_id)
        # Issue #217: system tabs (notes, past actions, diary, time, alarms,
        # ...) read live service state that `_interface_render_key` cannot
        # express — their params stay identical while the body changes. Never
        # serve a cached render for them, so an edit_note/diary/command refresh
        # inside a turn shows the current world, not the pre-mutation text.
        if (not is_system and cached is not None and cached[0] == render_key):
            # No input to generate_interface() changed since the last render
            # this turn. Reuse the text (issue #018): for ephemeral tabs it is
            # the in-memory derived render; for persistent tabs fall back to
            # the authoritative text freshly loaded from the DB.
            text = cached[1] if cached[1] is not None else record.interface_text
            if text is not None:
                return text

        app_record = None if is_system else self._app_registry.get_app(record.app_id)

        params = self._get_params_dict(record.params)
        new_interface = self._generate_interface(
            record.app_id, params, tab_label=record.tab_label, app_record=app_record,
            tab_id=tab_id, is_persistent=record.is_persistent,
        )

        if not record.is_persistent:
            # Issue #075: ephemeral tab UI is derived from its params, not
            # durable state. Keep the freshly rendered text only in the
            # per-turn cache and never rewrite interface_text/updated_at in the
            # DB. refresh_interfaces still assigns it to the in-memory record,
            # so get_agent_context renders it exactly as before.
            self._cache_interface(tab_id, render_key, new_interface)
            return new_interface

        # Persistent/system tab: keep the durable interface_text as today.
        if new_interface == record.interface_text:
            # The regenerated text is byte-for-byte what is already persisted.
            # Skip the UPDATE so idle turns do not churn updated_at or pay for
            # a redundant write (issue #064). The render key is still cached so
            # later calls this turn keep skipping regeneration (issue #018).
            self._cache_interface(tab_id, render_key, None)
            return new_interface

        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        self._svc.execute(
            "UPDATE agent_open_apps SET interface_text = ?, updated_at = ? WHERE id = ?",
            (new_interface, now, tab_id),
        )
        self._cache_interface(tab_id, render_key, None)

        return new_interface

    def refresh_interfaces(
        self, agent_id: str, records: Optional[list[AgentOpenAppRecord]] = None
    ) -> None:
        """Refresh interfaces for ``records`` (or all of the agent's tabs).

        A caller that already loaded the tab set can pass ``records`` to avoid a
        second full ``list_open_apps`` scan; the passed records are updated in
        place with their freshly rendered text (issue #026).
        """
        targets = records if records is not None else self.list_open_apps(agent_id)
        for rec in targets:
            iface = self.refresh_interface(rec.id, agent_id=agent_id, record=rec)
            if iface is not None:
                rec.interface_text = iface

    def sync_notes_tabs(self, agent_id: str, notes_manager) -> None:
        # Issue #292: the sync only needs ids and titles — use the projected
        # meta reader so multi-KB note bodies are never transferred here.
        notes = notes_manager.list_note_meta(agent_id)
        note_ids = {n["id"] for n in notes}

        existing_tabs = [r for r in self.list_open_apps(agent_id) if r.app_id == "__note__"]
        tab_by_note = {}
        for tab in existing_tabs:
            params = self._get_params_dict(tab.params)
            nid = params.get("note_id")
            if nid:
                tab_by_note[nid] = tab.id

        for note in notes:
            if note["id"] not in tab_by_note:
                self.open_app(
                    agent_id, "__note__",
                    tab_label=note["title"] or "untitled",
                    params={"note_id": note["id"], "agent_id": agent_id},
                    is_persistent=False,
                )

        for nid, tab_id in tab_by_note.items():
            if nid not in note_ids:
                self._svc.execute(
                    "DELETE FROM agent_open_apps WHERE id = ?", (tab_id,)
                )
                with self._interface_cache_lock:
                    self._interface_cache.pop(tab_id, None)

    def close_note_tabs(self, agent_id: str) -> None:
        """Delete every per-note ``__note__`` tab for ``agent_id`` (#256).

        Used when ``show_notes`` is off: the memory tier must vanish from the
        rebuilt world, and a later re-enable re-syncs from storage. Note rows
        themselves are untouched — only rendering is suppressed.
        """
        for rec in self.list_open_apps(agent_id):
            if rec.app_id == "__note__":
                self._svc.execute(
                    "DELETE FROM agent_open_apps WHERE id = ?", (rec.id,)
                )
                with self._interface_cache_lock:
                    self._interface_cache.pop(rec.id, None)

    def advance_turn(self, agent_id: str, notes_manager=None, show_notes: bool = True) -> None:
        """Progress state that advances once per agent interaction step.

        Note lifetimes are interaction-count based; ticking happens here (not in
        context rendering) so read/observe calls do not mutate state. A single
        sync before the tick adds tabs for newly created notes; the tick itself
        closes expired note tabs, so the old second sync was redundant (issue
        #026). Interfaces are regenerated once by the following
        ``get_agent_context`` call, so no refresh is done here.
        """
        # Turn boundary: drop all cached interface renders so system tabs that
        # read live service state are regenerated for the new turn (issue #018).
        with self._interface_cache_lock:
            self._interface_cache.clear()
        if notes_manager is None:
            return
        # Issue #256: no note-tab sync when notes are hidden — otherwise the
        # turn boundary would resurrect the tabs get_agent_context just hid.
        if show_notes:
            self.sync_notes_tabs(agent_id, notes_manager)
        else:
            self.close_note_tabs(agent_id)
        self._increment_note_counts(agent_id, notes_manager)

    def _apply_context_budget(
        self, sections: list[str], records: list[AgentOpenAppRecord],
        budget: Optional[int] = None,
    ) -> None:
        """Ephemerally compact oversized tab sections in place (issue #041).

        ``sections`` is the parallel assembly list built by get_agent_context:
        real tab sections sit at even indices, blank separators at odd ones.
        Only non-persistent, non-system app tabs are eligible — persistent and
        system tabs (notes, diary, time, past actions, context window, ...) keep
        their full text. The largest bodies are collapsed first (oldest tab
        breaks ties), so savings are maximised with the fewest hidden tabs.

        Stored ``interface_text`` is never modified: compaction is a pure
        assembly-time transform, so it costs no DB writes and a human still
        sees the full tab by reopening or re-executing it.
        """
        if budget is None:
            budget = getattr(self, "context_char_budget", _DEFAULT_CONTEXT_CHAR_BUDGET)
        if not budget or budget <= 0 or len(sections) < 2:
            return
        # Issue #528: the join exists only to measure — sum the parts.
        total = sum(len(s) for s in sections) + max(0, len(sections) - 1)
        if total <= budget:
            return

        candidates: list[tuple[int, str, int]] = []
        for pos, rec in enumerate(records):
            if rec.is_persistent:
                continue
            # Issue #258: per-note tabs are system tabs but agent-writable and
            # unbounded in count — make them eligible for body compaction so
            # they count toward (rather than defeat) the budget. Other system
            # tabs (clock, past actions, ...) keep their full text.
            if self._is_system_app(rec.app_id) and rec.app_id != "__note__":
                continue
            sec_pos = pos * 2
            if sec_pos < len(sections):
                candidates.append((len(sections[sec_pos]), str(rec.opened_at or ""), sec_pos))
        # Largest first; on equal size, oldest opened_at (lowest priority) first.
        candidates.sort(key=lambda c: (-c[0], c[1]))

        for _size, _opened, sec_pos in candidates:
            if total <= budget:
                break
            old = sections[sec_pos]
            new = _compact_tab_section(old)
            # Issue #568: a compaction can never increase the total — skip
            # anything that did not shrink (monotonic pass, guaranteed end).
            if new != old and len(new) < len(old):
                total -= len(old) - len(new)
                sections[sec_pos] = new

        if total <= budget:
            return

        # Issue #259: compaction only hides bodies — headers/separators survive,
        # so an uncapped tab count can still defeat the budget. Drop whole
        # low-priority (largest, non-note) sections behind one marker. Note
        # tabs stay visible (already compacted + count-capped above); stored
        # interface_text is untouched and reopening restores the full tab.
        drop_pool = [
            (len(sections[sec_pos]), str(rec.opened_at or ""), pos, sec_pos)
            for pos, rec in enumerate(records)
            if (not rec.is_persistent
                and not self._is_system_app(rec.app_id)
                and (sec_pos := pos * 2) < len(sections)
                and sections[pos * 2])
        ]
        drop_pool.sort(key=lambda c: (-c[0], c[1]))
        dropped = 0
        for _size, _opened, pos, sec_pos in drop_pool:
            if total <= budget:
                break
            total -= len(sections[sec_pos]) + 1  # section + its separator
            sections[sec_pos] = ""
            dropped += 1
        if dropped:
            # Squeeze out emptied sections, re-joining the survivors with
            # single separators (the even/odd assembly layout is rebuilt).
            kept = [sections[i] for i in range(0, len(sections), 2)
                    if sections[i]]
            sections[:] = []
            for i, s in enumerate(kept):
                if i:
                    sections.append("")
                sections.append(s)
            sections.append("")
            sections.append(_HIDDEN_TABS_MARKER.format(n=dropped))

    def get_agent_context(
        self,
        agent_id: str,
        max_past_actions: int = 15,
        show_context_window: bool = False,
        context_window: int = 4096,
        agent_can_change_max_past_actions: bool = False,
        show_notes: bool = True,
        show_diary: bool = True,
        show_time: bool = True,
        notes_manager=None,
    ) -> str:
        # Issue #217: the per-turn render cache (#018) is valid for ONE context
        # build only. Both dispatch paths call this method for every build —
        # the runner's pre-LLM prompt and post-command saved snapshot (#085),
        # and the simulator's per-command _ctx() (#081). Dropping the cache at
        # each build keeps the within-build reuse while preventing a second
        # build in the same turn from replaying pre-mutation text for tabs whose
        # handlers read live service state (notes, diary, past actions, clock).
        with self._interface_cache_lock:
            self._interface_cache.clear()
        self.ensure_persistent_tabs(agent_id, max_past_actions, show_context_window, agent_can_change_max_past_actions, show_notes, show_diary, show_time)
        if notes_manager is not None:
            if show_notes:
                self.sync_notes_tabs(agent_id, notes_manager)
            else:
                # Issue #256: show_notes=False must hide per-note __note__
                # tabs too, not just the __notes__ command tab. Delete them so
                # a mid-session flag flip takes effect immediately;
                # re-enabling re-syncs from storage (no note rows deleted).
                self.close_note_tabs(agent_id)
        # Load the tab set once, regenerate interfaces on those same records and
        # assemble context from them. Previously refresh_interfaces() and the
        # final list_open_apps() each re-listed the whole set (issue #026).
        records = self.list_open_apps(agent_id)
        self.refresh_interfaces(agent_id, records=records)

        if not records:
            return ""

        persistent = [r for r in records if r.is_persistent]
        non_persistent = [r for r in records if not r.is_persistent]
        records = persistent + non_persistent

        cw_record = None
        other_records: list[AgentOpenAppRecord] = []
        for rec in records:
            if rec.app_id == "__context_window__":
                cw_record = rec
            else:
                other_records.append(rec)

        def _format_section(rec: AgentOpenAppRecord, index: int) -> str:
            # Issue #528: the old idx split rejoined text[:idx]+text[idx:],
            # i.e. the whole text, in both branches — one format, no split.
            return f"[tab {index}] {rec.interface_text}"

        filtered_records = [rec for rec in other_records if rec.interface_text]
        # Issue #258: cap the number of per-note tabs rendered per rebuild.
        # The rest collapse into a single marker; full notes stay available
        # via list_notes and re-render when the count drops.
        hidden_notes = 0
        note_seen = 0
        kept_records: list[AgentOpenAppRecord] = []
        for rec in filtered_records:
            if rec.app_id == "__note__":
                note_seen += 1
                if note_seen > _MAX_NOTE_TABS_PER_CONTEXT:
                    hidden_notes += 1
                    continue
            kept_records.append(rec)
        filtered_records = kept_records
        sections: list[str] = []
        for i, rec in enumerate(filtered_records, start=1):
            if sections:
                sections.append("")
            sections.append(_format_section(rec, i))

        # Issue #041: apply the soft assembled-context budget before the final
        # join / token accounting so __context_window__ reports post-compaction
        # usage. Compaction is ephemeral (assembly list only), never a DB write.
        # Issue #498: the char budget is tokens-blind — with a small
        # context_window the CW tab could report >100% usage while the
        # budget never engaged. Clamp to the same char<->token mapping the
        # no-tiktoken counter uses so Usage stays <=100% at the ceiling.
        derived = context_window * 4 if context_window and context_window > 0 else None
        configured = getattr(self, "context_char_budget", _DEFAULT_CONTEXT_CHAR_BUDGET)
        effective = min(b for b in (configured, derived)
                        if isinstance(b, int) and b > 0) or None
        self._apply_context_budget(sections, filtered_records, budget=effective)
        if hidden_notes:
            sections.append("")
            sections.append(_NOTE_TABS_HIDDEN_MARKER.format(n=hidden_notes))

        context_without_cw = "\n".join(sections)

        if cw_record is not None:
            cw_index = len(filtered_records) + 1
            cw_is_system = self._is_system_app(cw_record.app_id)
            cw_app_record = None if cw_is_system else self._app_registry.get_app(cw_record.app_id)

            def _render_cw_section_text(used: int) -> str:
                """Render only the CW section body, without any DB writes.

                Issue #298: the fixed-point loop only needs this section's
                length — building the whole joined context per pass to
                measure it is pure waste. Length composes arithmetically
                (see below); the full join happens once, after convergence.
                """
                iface = self._generate_interface(
                    cw_record.app_id,
                    {"used_tokens": used, "max_tokens": context_window},
                    tab_label=cw_record.tab_label,
                    app_record=cw_app_record,
                    tab_id=cw_record.id,
                    is_persistent=cw_record.is_persistent,
                )
                if not iface:
                    return ""
                return _format_section(
                    AgentOpenAppRecord(
                        id=cw_record.id,
                        agent_id=cw_record.agent_id,
                        app_id=cw_record.app_id,
                        interface_text=iface,
                        is_persistent=cw_record.is_persistent,
                    ),
                    cw_index,
                )

            def _render_cw_section(used: int) -> str:
                """Render the CW section for a candidate count without any DB writes."""
                cw_text = _render_cw_section_text(used)
                if not cw_text:
                    return ""
                secs = list(sections)
                if secs:
                    secs.append("")
                secs.append(cw_text)
                return "\n".join(secs)

            # The CW tab's own rendered text is part of the assembled context, so
            # the figure it displays must include itself (issue #017).
            #
            # Issue #157: converge on the CW section's own tiny footprint instead
            # of re-encoding the whole body twice per turn. The reported value is
            # the fixed point of "tokens of the assembled context rendered with
            # this value". f(n) only changes when n's digit/comma width changes,
            # so two or three bounded passes suffice; each pass is one real
            # count, never an extra refresh_interfaces() sweep. Counting the
            # pre-update render first is what makes the self-reference exact.
            used_tokens = _count_tokens(context_without_cw)
            for _ in range(6):
                # Joined layout is sections + [""] + [cw_text] when tabs
                # exist (two extra "\n" separators), else the section alone —
                # so the candidate length is exact without building it.
                cw_text = _render_cw_section_text(used_tokens)
                if cw_text:
                    total = len(context_without_cw) + (2 if sections else 0) + len(cw_text)
                else:
                    total = len(context_without_cw)
                if _TIKTOKEN_ENCODING is None:
                    nxt = total // 4
                else:
                    candidate = _render_cw_section(used_tokens)
                    nxt = _count_tokens(candidate) if candidate else _count_tokens(context_without_cw)
                if nxt == used_tokens:
                    break
                used_tokens = nxt

            # Persist the finalized count and refresh the stored interface exactly
            # once so the displayed, stored and returned values agree.
            self.update_tab_params(
                cw_record.id,
                {"used_tokens": used_tokens, "max_tokens": context_window},
                agent_id=agent_id,
            )
            cw_interface = self.refresh_interface(cw_record.id, agent_id=agent_id)
            if cw_interface:
                if sections:
                    sections.append("")
                cw_text = _format_section(
                    AgentOpenAppRecord(
                        id=cw_record.id,
                        agent_id=cw_record.agent_id,
                        app_id=cw_record.app_id,
                        interface_text=cw_interface,
                        is_persistent=cw_record.is_persistent,
                    ),
                    cw_index,
                )
                sections.append(cw_text)

        return "\n".join(sections)

    def _increment_note_counts(self, agent_id: str, notes_manager) -> bool:
        """Tick note lifetimes once; return whether any note state changed.

        Interface regeneration is deliberately NOT done here (issue #026): that
        was a hidden full refresh pass on every turn with notes. ``advance_turn``
        is a state-only boundary; the following ``get_agent_context`` regenerates
        interfaces once for the whole tab set.
        Issue #555: one projected existence check (cheap no-op when no note
        tabs are open), one full scan only when needed, then a single batch
        tick instead of two statements per tab.
        """
        probe = self._svc.query_one(
            "SELECT 1 AS one FROM agent_open_apps WHERE agent_id = ? AND app_id = '__note__' LIMIT 1",
            (agent_id,),
        )
        if probe is None:
            return False
        note_tabs: list[tuple[str, str]] = []
        for rec in self.list_open_apps(agent_id):
            if rec.app_id == "__note__":
                params = self._get_params_dict(rec.params)
                note_id = params.get("note_id", "")
                if note_id:
                    note_tabs.append((rec.id, note_id))
        if not note_tabs:
            return False
        # Issue #144: tick only the tab owner's rows (batch keeps scoping).
        expired = notes_manager.tick_note_lifetimes(
            [nid for _, nid in note_tabs], agent_id,
        )
        changed = False
        for tab_id, note_id in note_tabs:
            if note_id in expired:
                try:
                    self.close_tab(tab_id, agent_id=agent_id)
                    changed = True
                except ValueError:
                    pass
            else:
                changed = True
        return changed

    def set_tab_persistence(self, tab_id: str, persistent: bool, agent_id: Optional[str] = None) -> None:
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if agent_id is None:
            self._svc.execute(
                "UPDATE agent_open_apps SET is_persistent = ?, updated_at = ? WHERE id = ?",
                (int(persistent), now, tab_id),
            )
        else:
            self._svc.execute(
                "UPDATE agent_open_apps SET is_persistent = ?, updated_at = ? WHERE id = ? AND agent_id = ?",
                (int(persistent), now, tab_id, agent_id),
            )
        with self._interface_cache_lock:
            self._interface_cache.pop(tab_id, None)

    def find_open_tab(self, agent_id: str, app_id: str,
                      tab_label: Optional[str] = None) -> Optional[AgentOpenAppRecord]:
        """Return the single open tab for (agent, app, label), if any (#537).

        The capped ``list_open_tabs`` prefix scan can miss a labeled tab when
        the agent has many tabs open, and the module-global fallback then
        leaked another tab's state into a fresh tab. This direct bounded
        query (one row) makes labeled reads precise regardless of tab count.
        ``None`` labels match label-less tabs, mirroring the in-memory
        ``_find_tab_by_app_and_label`` semantics.
        """
        row = self._svc.query_one(
            """SELECT * FROM agent_open_apps
             WHERE agent_id = ? AND app_id = ?
               AND (tab_label = ? OR (tab_label IS NULL AND ? IS NULL))
             ORDER BY opened_at LIMIT 1""",
            (agent_id, app_id, tab_label, tab_label),
        )
        return self._row_to_record(row) if row else None

    def _find_tab_by_app_and_label(self, agent_id: str, app_id: str, tab_label: str) -> Optional[AgentOpenAppRecord]:
        # Issue #432: projected, owner-scoped lookup — the old body walked
        # list_open_apps() (SELECT * incl. multi-KB params/interface_text)
        # on every _update_tabs funnel call. Identity columns only; strict
        # equality preserves the old Python `==` semantics exactly (NULL
        # rows match only a None lookup).
        rows = self._svc.query(
            "SELECT id, app_id, tab_label FROM agent_open_apps "
            "WHERE agent_id = ? AND app_id = ? ORDER BY opened_at",
            (agent_id, app_id),
        )
        want = tab_label if tab_label is not None else None
        for r in rows:
            if r["tab_label"] == want:
                rec = AgentOpenAppRecord()
                rec.id = r["id"]
                rec.agent_id = agent_id
                rec.app_id = r["app_id"]
                rec.tab_label = r["tab_label"]
                return rec
        return None

    def update_tab_params(self, tab_id: str, params: dict, agent_id: Optional[str] = None) -> None:
        if agent_id is None:
            existing = self._svc.query_one(
                "SELECT params FROM agent_open_apps WHERE id = ?", (tab_id,)
            )
        else:
            existing = self._svc.query_one(
                "SELECT params FROM agent_open_apps WHERE id = ? AND agent_id = ?",
                (tab_id, agent_id),
            )
        if existing is None:
            # No owned tab with that id: never create/alter a foreign tab.
            return
        old_params = {}
        if existing["params"]:
            try:
                old_params = json.loads(existing["params"])
            except (json.JSONDecodeError, TypeError):
                pass
        # Issue #260: every caller of this mutator (app-emitted `_update_tabs`,
        # runner/simulator helpers, system-tab bookkeeping) gets the same
        # harness-key filter that open_app applies. `dict(params)` keeps the
        # existing pair-list contract and still raises the same TypeError/
        # ValueError for scalar garbage, which the _update_tabs funnel now
        # rejects before calling this method.
        from core.agent.command_input import RESERVED_ACTION_KEYS

        incoming = {
            key: value for key, value in dict(params).items()
            if not (isinstance(key, str) and key in RESERVED_ACTION_KEYS)
        }
        merged = {}
        merged.update(old_params)
        merged.update(incoming)
        persisted = _json_persist_safe(merged)
        # Issue #542: old_params comes from json.loads, so it is already a
        # plain cycle-free dict — sanitizing it again just to compare walks
        # the whole tree a second time. Compare directly.
        if persisted == old_params:
            # The merge is a no-op versus what is already stored: skip the
            # UPDATE so unchanged params do not churn updated_at or pay for a
            # redundant JSON serialize + write (issue #064). Still invalidate
            # the interface cache exactly as a real update does, preserving
            # the refresh side effect callers rely on.
            with self._interface_cache_lock:
                self._interface_cache.pop(tab_id, None)
            return
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        if agent_id is None:
            self._svc.execute(
                "UPDATE agent_open_apps SET params = ?, updated_at = ? WHERE id = ?",
                (json.dumps(persisted), now, tab_id),
            )
        else:
            self._svc.execute(
                "UPDATE agent_open_apps SET params = ?, updated_at = ? WHERE id = ? AND agent_id = ?",
                (json.dumps(persisted), now, tab_id, agent_id),
            )
        with self._interface_cache_lock:
            self._interface_cache.pop(tab_id, None)

    def _row_to_record(self, row) -> AgentOpenAppRecord:
        return AgentOpenAppRecord(
            id=str(row["id"]),
            agent_id=row["agent_id"],
            app_id=row["app_id"],
            tab_label=row["tab_label"],
            params=row["params"],
            interface_text=row["interface_text"],
            is_persistent=bool(row["is_persistent"]),
            opened_at=row["opened_at"],
            updated_at=row["updated_at"],
        )
