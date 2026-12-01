"""Agent Simulation CLI — JSON protocol for testing agent context coherence.

All output is JSON-wrapped. Input accepts plain text (treated as agent
input) or JSON objects/arrays (commands or batched commands).

Usage: python main.py -s
"""

from __future__ import annotations

import json
import logging
import shlex
import sys
from pathlib import Path
from typing import Optional

from rich.panel import Panel
from rich.text import Text
from rich import box as rich_box
from cli_service.display import console, print_banner, print_error, print_warning, print_hint

from core.time.alarm_service import (
    collect_alarm_notification,
    collect_alarm_notification_with_ids,
    render_alarm_notification,
)
from core.agent.command_input import (
    agent_identity_line as _agent_identity_line,
    app_not_found_error as _app_not_found_error,
    array_element_error as _array_element_error,
    clamp_max_past_actions,
    close_result as _close_result,
    command_result as _command_result,
    coerce_tab_label as _coerce_tab_label,
    context_observation,
    apps_observation,
    help_catalog,
    help_observation,
    hidden_context_tabs,
    input_command_payload,
    input_past_action,
    tabs_observation,
    coerce_app_id as _coerce_app_id,
    coerce_time_value as _coerce_time_value,
    error_result,
    is_positive_duration,
    is_paused,
    normalize_alarm_time as _normalize_alarm_time,
    normalize_command,
    normalize_time_type as _normalize_time_type,
    fix_json_keys as _fix_json_keys,
    open_result as _open_result,
    parse_json_block as _parse_json_block_shared,
    paused_error,
    MAX_PAST_ACTIONS_CAP,
    MIN_PAST_ACTIONS,
    normalize_item as _normalize,
    note_result as _note_result,
    RECOGNIZED_COMMANDS as _RECOGNIZED_COMMANDS_SHARED,
    NOTE_MAX_INTERACTIONS_CAP as _NOTE_MAX_INTERACTIONS_CAP,
    clamp_note_lifetime as _clamp_note_lifetime,
    truncate_note_title as _truncate_note_title,
    resolve_context_window,
    target_from_raw as _target_from_raw,
    past_actions_error,
    service_unavailable_error,
    strip_reserved_action_keys as _strip_reserved_action_keys,
    unescape_input_quotes as _unescape_input_quotes,
    unknown_command_error as _unknown_command_error,
)

# Gate-unblock: core/ is frozen (COORDINATION.md "Growth is extension-only" /
# agent.md). These values live in the production runner inline on main, so the
# simulator keeps its own copies instead of importing symbols a frozen core
# cannot provide. Semantics are identical to AgentRunner's inline handling.
MAX_ALARM_MESSAGE_CHARS = 500
PAST_ALARM_ERROR = "Alarm time is in the past"
PAST_WAIT_UNTIL_ERROR = "Target time is in the past"


def _normalize_alarm_message(value) -> str:
    """Match the runner's ``str(cmd_obj.get("message", "") or "")`` coercion."""
    return str(value or "")


logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "cognithor.db"
APPS_DIR = Path(__file__).resolve().parent.parent / "apps"

PYSQLCIPHER_AVAILABLE = False
try:
    from pysqlcipher3 import dbapi2 as _pysqlcipher
    PYSQLCIPHER_AVAILABLE = True
except ImportError:
    pass


def _detect_encryption() -> bool:
    if not DB_PATH.exists():
        return PYSQLCIPHER_AVAILABLE
    import sqlite3
    try:
        conn = sqlite3.connect(str(DB_PATH))
        conn.execute("SELECT name FROM sqlite_master LIMIT 1")
        conn.close()
        return False
    except sqlite3.DatabaseError:
        pass
    try:
        from secure_db_service import SecureDbService
        svc = SecureDbService(db_path=DB_PATH, use_encryption=True)
        svc.query_one("SELECT 1")
        return True
    except Exception:
        pass
    return False


def _init_services(
    use_encryption: bool = False,
    db_path: Path | str | None = None,
    apps_dir: Path | str | None = None,
    log_db_path: Path | str | None = None,
) -> dict:
    """Build all services. Optional paths exist so tests can use temp dirs;
    defaults preserve production behaviour (human simulator entry)."""
    db_path = Path(db_path) if db_path is not None else DB_PATH
    apps_dir = str(apps_dir) if apps_dir is not None else str(APPS_DIR)
    log_db_path = str(log_db_path) if log_db_path is not None else str(DATA_DIR / "cognithor_logs.db")
    from secure_db_service import SecureDbService
    from log_service import LogDatabase, LogService
    from endpoint.database import Tracker
    from api_service.database import ApiConfigManager
    from agents_service.database import AgentManager
    from apps_service.database import AppRegistry, AgentAppManager
    from core import AppTabManager, ListAppsHandler, PastActionsService, PastActionsHandler, TimeService, TimeHandler, AlarmService, AlarmScheduler, NotesManager, NotesCommandHandler, NoteTabHandler, DiaryService, DiaryHandler
    from core.context_window import ContextWindowHandler

    log_db = LogDatabase(
        db_path=log_db_path,
        use_encryption=use_encryption,
    )
    log_svc = LogService(database=log_db)

    import logging
    from log_service import DbLogHandler
    logging.getLogger().addHandler(DbLogHandler(log_svc))

    svc = SecureDbService(
        db_path=db_path,
        use_encryption=use_encryption,
        wal_mode=True,
        retry_attempts=5,
        retry_delay_seconds=0.1,
        service_name="Cognithor",
        key_name="db_key",
    )

    tracker = Tracker(db_path=str(db_path), svc=svc, log_service=log_svc)
    config_mgr = ApiConfigManager(db_path=str(db_path), svc=svc, key_name="db_key")
    agent_mgr = AgentManager(svc=svc)

    app_registry = AppRegistry(svc=svc)
    app_registry.scan_apps_directory(apps_dir)
    agent_app_mgr = AgentAppManager(svc=svc)

    past_actions_svc = PastActionsService(svc=svc)

    app_tab_mgr = AppTabManager(svc=svc, app_registry=app_registry, agent_app_mgr=agent_app_mgr)
    notes_manager = NotesManager(svc=svc)
    app_tab_mgr.scan_app_handlers(apps_dir)
    app_tab_mgr.register_handler("__list_apps__", ListAppsHandler(app_registry, agent_app_mgr))
    app_tab_mgr.register_handler("__past_actions__", PastActionsHandler(past_actions_svc))
    app_tab_mgr.register_handler("__context_window__", ContextWindowHandler())
    app_tab_mgr.register_handler("__notes__", NotesCommandHandler())
    app_tab_mgr.register_handler("__note__", NoteTabHandler(notes_manager))

    diary_svc = DiaryService(svc=svc)
    time_svc = TimeService(svc=svc)
    alarm_svc = AlarmService(svc=svc, time_svc=time_svc)
    alarm_scheduler = AlarmScheduler(svc=svc, time_svc=time_svc, agent_mgr=agent_mgr,
                                     past_actions_svc=past_actions_svc)
    alarm_scheduler.start()
    app_tab_mgr.register_handler("__diary__", DiaryHandler(diary_svc, time_svc))
    app_tab_mgr.register_handler("__time__", TimeHandler(time_svc, alarm_svc))

    return {
        "svc": svc,
        "config_mgr": config_mgr,
        "agent_mgr": agent_mgr,
        "app_registry": app_registry,
        "agent_app_mgr": agent_app_mgr,
        "app_tab_mgr": app_tab_mgr,
        "time_svc": time_svc,
        "alarm_svc": alarm_svc,
        "alarm_scheduler": alarm_scheduler,
        "past_actions_svc": past_actions_svc,
        "notes_manager": notes_manager,
        "diary_svc": diary_svc,
    }


def _oj(data: dict, indent: Optional[int] = None) -> str:
    return json.dumps(data, indent=indent)


def _context(
    agent_id: str,
    app_tab_mgr,
    max_past_actions=15,
    show_context_window=False,
    context_window=4096,
    agent_can_change_max_past_actions=False,
    show_notes=True,
    show_diary=True,
    show_time=True,
    notes_manager=None,
    agent_mgr=None,
    alarm_notification: str = "",
) -> str:
    ctx = app_tab_mgr.get_agent_context(
        agent_id,
        max_past_actions=max_past_actions,
        show_context_window=show_context_window,
        context_window=context_window,
        agent_can_change_max_past_actions=agent_can_change_max_past_actions,
        show_notes=show_notes,
        show_diary=show_diary,
        show_time=show_time,
        notes_manager=notes_manager,
    )
    # Issue #116: mirror production AgentRunner — the fired-alarm banner is
    # prepended to the context the human/agent actually sees, and saved in the
    # same single source of truth (issue #082) rather than omitted entirely.
    if alarm_notification:
        ctx = alarm_notification + "\n\n" + ctx if ctx else alarm_notification
    if agent_mgr:
        agent_mgr.save_agent_context(agent_id, ctx)
    return ctx


def _context_kwargs_from_agent(agent: Optional[object]) -> dict:
    """Resolve every context-visibility flag from the agent in one place.

    Single source of truth shared by the dispatch path (``_dispatch._ctx``)
    and the plain-input path (``_handle_input``), so a flag added to one can
    never silently drift from the other (issue #096). Defaults mirror the
    production AgentRunner.
    """
    def flag(name: str, default):
        return getattr(agent, name, default) if agent is not None else default

    return {
        "max_past_actions": clamp_max_past_actions(flag("max_past_actions", 15)),
        "show_context_window": flag("show_context_window", False),
        "context_window": resolve_context_window(flag("context_window", 4096)),
        "agent_can_change_max_past_actions": flag("agent_can_change_max_past_actions", False),
        "show_notes": flag("show_notes", True),
        "show_diary": flag("show_diary", True),
        "show_time": flag("show_time", True),
    }


def _handle_open(args: dict, services: dict, agent_id: str) -> Optional[dict]:
    # Issue #207: coerce falsy/non-string ids through the same shared helper as
    # the runner, so a malformed app_id is refused identically on both paths
    # instead of crashing one of them in `_is_system_app`.
    app_id = _coerce_app_id(_target_from_raw(args, "app_id", default=None))
    # Issue #485: coerce through the shared helper so a non-string label
    # cannot reach the SQLite bind in open_app (both dispatch paths catch
    # only ValueError there). A coerced "" opens with an empty label.
    tab_label = _coerce_tab_label(args.get("tab_label"))
    params = args.get("params")
    # Issue #146: mirror AgentRunner._do_open_app — strip model-supplied
    # harness keys and inject the TRUSTED acting agent_id before open_app so the
    # simulator cannot be driven to persist/render forged trusted values (this
    # also covers issue #144's __note__ owner scoping).
    params = _strip_reserved_action_keys(params) if isinstance(params, dict) else {}
    params["agent_id"] = agent_id

    app_tab_mgr = services["app_tab_mgr"]
    app_registry = services["app_registry"]

    app = app_registry.get_app(app_id) if app_id and not app_id.startswith("__") else None
    if app is None and not (app_id and app_id.startswith("__")):
        return _app_not_found_error(app_id)

    try:
        tab_id, interface = app_tab_mgr.open_app(
            agent_id=agent_id,
            app_id=app_id,
            tab_label=tab_label,
            params=params,
        )
        return _open_result(tab_id, app_id, interface)
    except ValueError as e:
        return error_result(str(e))


def _handle_close(args: dict, services: dict, agent_id: str) -> Optional[dict]:
    tab_id = _target_from_raw(args, "tab_id")
    if not tab_id:
        return error_result("tab_id required")

    app_tab_mgr = services["app_tab_mgr"]
    try:
        if app_tab_mgr.close_tab(tab_id, agent_id=agent_id):
            return _close_result(tab_id)
        return error_result(f"Tab '{tab_id}' not found")
    except ValueError as e:
        return error_result(str(e))


def _process_tab_operations(result: dict, services: dict, agent_id: str) -> tuple:
    return services["app_tab_mgr"].process_tab_operations(result, agent_id)


def _handle_input(
    content: str,
    services: dict,
    agent_id: str,
    agent: Optional[object] = None,
    alarm_notification: str = "",
) -> dict:
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        parsed = {"raw": content}

    app_tab_mgr = services["app_tab_mgr"]
    # Issue #096: use the same flag resolution as every dispatch command so the
    # plain-input view no longer exposes __notes__/__diary__ tabs that
    # production hides for this agent (a human must see what the agent sees).
    flags = _context_kwargs_from_agent(agent)

    # Issue #207: alarm collection happens once per dispatch, in _dispatch.
    # Collecting again here would find the just-fired alarms already marked
    # triggered and downgrade the full banner to a compact reminder — unlike
    # production AgentRunner, which collects once and reuses the result. Pass
    # that single value through to the shared builder (#116).
    ctx = _context(
        agent_id, app_tab_mgr,
        notes_manager=services.get("notes_manager"),
        agent_mgr=services.get("agent_mgr"),
        alarm_notification=alarm_notification,
        **flags,
    )

    # Bounded observability marker (issue #096): let a human in the simulator
    # see *why* the context looks the way it does, without leaking any content
    # or adding tokens to the rebuilt context itself.
    hidden_tabs = hidden_context_tabs(flags["show_notes"], flags["show_diary"])

    # Issue #317: the observation payload is shared with AgentRunner so the
    # command-less `input` form cannot drift between the two dispatch paths.
    return input_command_payload(content, parsed, ctx, hidden_tabs)


# Bare-key quoting, shortcut-key objects and command aliases are shared with
# the production AgentRunner via core.agent.command_input (issue #101). The
# local aliases `_fix_json_keys` / `_normalize` above keep call sites unchanged.


def _parse_json_block(text: str, start: int) -> tuple[dict, int]:
    # Delegate to the shared scanner (issue #067). Issue #111: embedded blocks
    # now get the same bare-key quoting the production runner applies before
    # json.loads, so model shorthand such as ``{command: "wait", duration: 5}``
    # is accepted in free-form text too (previously it only worked whole-input).
    return _parse_json_block_shared(text, start, fix_keys=True)


# Issue #579: the embedded extractor must accept exactly what the runner's
# brace scan accepts (notably context/tabs/apps/help/quit/exit from #280).
# One shared set in core.agent.command_input is the single source of truth so
# the accepted input set cannot drift again.
_RECOGNIZED_EMBEDDED_COMMANDS = _RECOGNIZED_COMMANDS_SHARED


def _extract_embedded_commands(raw: str) -> list[dict]:
    commands = []
    i = 0
    while i < len(raw):
        brace_pos = raw.find('{', i)
        if brace_pos == -1:
            break
        try:
            cmd_obj, end = _parse_json_block(raw, brace_pos)
        except (ValueError, json.JSONDecodeError):
            i = brace_pos + 1
            continue
        if isinstance(cmd_obj, dict):
            # Issue #111: embedded free-form blocks must receive the same three
            # input normalizations the structured path applies in _dispatch
            # (_normalize/normalize_command) and the production runner applies
            # in its scanner. Without this, model text that production executes
            # yields "Nothing matched" here and breaks the human-sim loop.
            cmd_obj = _normalize(cmd_obj)
            command = normalize_command(str(cmd_obj.get("command", "")).lower())
            # Issue #580: carry every command-bearing block, not just
            # recognized ones — a present-but-unrecognized name is an
            # observable Unknown-command rejection on the runner, and
            # _dispatch must emit the same shared error instead of silently
            # dropping it. Command-less blocks stay dropped (the runner's
            # #317 input form handles those on its own path).
            if command in _RECOGNIZED_EMBEDDED_COMMANDS or command:
                commands.append(cmd_obj)
        i = end
    return commands


def _dispatch(
    raw: str,
    services: dict,
    agent_id: str,
    agent: Optional[object] = None,
    alarm_notification: Optional[str] = None,
) -> list[dict]:
    # Issue #554: one scoped connection per turn — the service delegates
    # share it instead of opening/closing per accessor call. Guarded for
    # offline/stub service dicts in tests.
    _svc = services.get("svc") if isinstance(services, dict) else None
    if _svc is None or getattr(_svc, "degraded", False):
        return _dispatch_inner(raw, services, agent_id, agent, alarm_notification)
    with _svc.request_connection():
        return _dispatch_inner(raw, services, agent_id, agent, alarm_notification)


def _dispatch_inner(
    raw: str,
    services: dict,
    agent_id: str,
    agent: Optional[object] = None,
    alarm_notification: Optional[str] = None,
) -> list[dict]:
    results = []
    raw = raw.strip()

    if not raw:
        return results

    time_svc = services.get("time_svc")
    alarm_svc = services.get("alarm_svc")
    past_actions_svc = services.get("past_actions_svc")
    notes_manager = services.get("notes_manager")
    diary_svc = services.get("diary_svc")

    # Issue #363: resolve ONE authoritative agent record before any flags,
    # permission checks, time advance, context persistence or command dispatch.
    # The REPL caches the record it selected, so an external update used to be
    # invisible and a deleted agent kept accepting commands. Production reloads
    # every run and refuses a missing agent; mirror that and fail closed with no
    # notes/tabs/past actions. The cached object is only a fallback for
    # manager-less legacy callers.
    mgr = services.get("agent_mgr")
    if mgr is not None:
        fresh_agent = mgr.get_agent(agent_id)
        if fresh_agent is None:
            results.append({"type": "error",
                            "data": error_result(f"Agent not found: {agent_id}")})
            return results
        agent = fresh_agent

    # Issue #096: resolve flags through the shared helper so dispatch and the
    # plain-input path cannot drift when a visibility flag is added later.
    flags = _context_kwargs_from_agent(agent)
    max_pa = flags["max_past_actions"]
    acc = flags["agent_can_change_max_past_actions"]

    # Issue #225: production AgentRunner.run() refuses the WHOLE turn for a
    # paused agent before advancing time, rebuilding context or handling any
    # command. Mirror that gate here with the freshly resolved record, so a
    # human rehearsing a paused agent cannot see a fabricated successful turn
    # production would never perform.
    # Issue #464: a refused paused turn writes zero history on both paths.
    # Production run() raises before its only past-action recording block,
    # so the simulator must not persist a user row, an assistant row, or
    # trim either — the refusal is observable in-turn only.
    if is_paused(agent):
        err = error_result(paused_error(agent_id))
        results.append({"type": "error", "data": err})
        return results

    # Issue #116: fire due alarms and build the ringing banner once per
    # dispatch (production AgentRunner does this once per run()), so every
    # context emitted in this batch mirrors what the model would actually see.
    # #484: a caller that already collected the banner for the startup
    # panel passes it in, so the first dispatch does not consume the same due
    # alarm a second time and downgrade the banner to the compact reminder.
    # Issue #289: collection is stateful (check_alarms marks rows triggered),
    # so collecting eagerly here throws the one-shot full banner away on
    # branches that never emit a context (help/quit/unknown-command, error
    # rejections). Collect lazily on the first _ctx() call instead, caching
    # one banner per dispatch — a branch that emits no context leaves the
    # alarm un-fired, matching production's "collect once, prepend to the
    # delivered context" rule. The firing is scoped to alarms that already
    # exist: one created by a command in this same batch fires on the next
    # dispatch, exactly like production's next-turn collect.
    _alarm_scope: Optional[frozenset] = None
    if alarm_svc is not None:
        try:
            _alarm_scope = frozenset(a["id"] for a in alarm_svc.list_alarms(agent_id))
        except Exception:
            _alarm_scope = None
    # Issue #248: the banner is re-rendered from current DB state after an
    # in-turn acknowledge, so keep it in a holder plus the fresh ids captured
    # at collect time. A caller-supplied banner (#484) is already final.
    _banner: list = [alarm_notification or ""]
    alarm_fresh_ids: set = set()
    _alarm_cache: dict = {
        "collected": alarm_notification is not None,
        "banner": alarm_notification or "",
    }
    # Issue #525: set by _ctx() below; the dispatch-tail save runs only when
    # at least one context panel was emitted (see the tail comment).
    _ctx_called = False

    def _get_alarm() -> str:
        if not _alarm_cache["collected"]:
            _alarm_cache["collected"] = True
            banner, fresh = collect_alarm_notification_with_ids(
                alarm_svc, agent_id, only_ids=_alarm_scope)
            _banner[0] = banner
            alarm_fresh_ids.clear()
            alarm_fresh_ids.update(fresh)
            _alarm_cache["banner"] = banner
        return _alarm_cache["banner"]

    def _peek_alarm() -> str:
        # The dispatch-tail save (issue #525) must persist what was shown,
        # not fire a fresh collection on a turn that displayed nothing.
        if not _alarm_cache["collected"]:
            return ""
        return _alarm_cache["banner"]

    def _ctx(persist: bool = True) -> str:
        # Mirror production AgentRunner: every context we emit during dispatch
        # is also persisted as the agent's saved-context snapshot, so saved
        # state matches what the human/agent was just shown (issue #081).
        # Issue #525: intermediate contexts in a batch exist for human
        # observation only; persisting each one multiplies full-blob DB
        # writes by batch length while all but the last snapshot are
        # immediately overwritten. Persist on demand; the dispatch tail
        # saves the final world exactly once.
        # Re-resolve flags each call so config-command updates are respected.
        nonlocal _ctx_called
        _ctx_called = True
        # Issue #421: the same bounded identity line production prepends to
        # the model prompt, so the rehearsed world shows what the model saw.
        shown_agent = agent if agent is not None else None
        shown_name = getattr(shown_agent, "name", "") if shown_agent is not None else ""
        return _agent_identity_line(shown_name, agent_id) + "\n\n" + _context(
            agent_id, services["app_tab_mgr"],
            notes_manager=notes_manager,
            agent_mgr=services.get("agent_mgr") if persist else None,
            alarm_notification=_get_alarm(),
            **_context_kwargs_from_agent(agent),
        )

    def _record_observation(payload: dict) -> None:
        # Issue #087: observation commands return large payloads that are also
        # echoed back into every rebuilt context (via __past_actions__). Persist
        # only a compact acknowledgement to past actions so repeated observation
        # does not duplicate the whole world into history. The full payload is
        # still returned to the caller/agent for observation.
        if past_actions_svc:
            past_actions_svc.record_action(
                agent_id, "assistant", json.dumps(payload), time_svc=time_svc,
            )

    # Advance note lifetimes/state once per submitted interaction (batch/command),
    # not on every context render.
    services["app_tab_mgr"].advance_turn(agent_id, notes_manager=notes_manager,
                                         show_notes=flags["show_notes"])

    # Issue #232: whole-input quote unescaping is a shared normalization with
    # the production runner (core.agent.command_input), not a simulator-only
    # convenience, so the accepted wire form cannot drift between the two paths.
    clean = _unescape_input_quotes(raw)
    clean = _fix_json_keys(clean)
    embedded_mode = False
    try:
        parsed = json.loads(clean)
        items = parsed if isinstance(parsed, list) else [parsed]
    except json.JSONDecodeError:
        # Issue #336: the embedded extractor must also read the normalized
        # text the runner brace-scans (unescaped + fix_keys-ed `clean`), or an
        # escaped-quote command embedded in prose executes in production but
        # reports "Nothing matched" here. Try the raw text first: a whole
        # command whose *string values* contain escaped quotes (e.g. a nested
        # verdicts_json payload) parses correctly from raw, while `clean`
        # would corrupt those values — mirroring the runner's guard, which
        # only adopts the unescaped text when the raw text has no parseable
        # block but the unescaped text does.
        embedded = _extract_embedded_commands(raw)
        if not embedded:
            embedded = _extract_embedded_commands(clean)
        if not embedded:
            err = {"error": "Nothing matched with the available command", "raw_input": raw}
            if past_actions_svc:
                # Issue #277: no user-role row (production records none);
                # the assistant error row is the observable outcome.
                past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                )
                past_actions_svc.trim_actions(agent_id, max_pa)
            results.append({"type": "context", "content": _ctx()})
            return results
        items = embedded
        embedded_mode = True
        # Issue #277: no user-role row — production records no per-command
        # user history, so rehearsed history stays byte-identical. The outcome
        # below is still returned in-turn for the human to read.

    for item in items:
        item_raw = json.dumps(item) if isinstance(item, dict) else str(item)

        if not isinstance(item, dict):
            # Issue #439: one shared builder with the runner's array branch.
            err = _array_element_error(item)
            if past_actions_svc:
                # Issue #277: assistant outcome row only, matching production.
                past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                )
            continue

        # Issue #241: embedded free-form blocks were already normalized once by
        # _extract_embedded_commands, mirroring the runner's single pass.
        # normalize_item is first-match-wins and therefore NOT idempotent: a
        # second pass can rewrite another shortcut key (e.g. a trailing
        # "wait") into a different command than production executes. Only
        # structured (whole-input) items need normalization here.
        if not embedded_mode:
            item = _normalize(item)
        # Coerce a non-string ``command`` before .lower() so malformed values
        # like {"command": 5} are tolerated here just as in production — the
        # AgentRunner applies the same defensive str() (issue #126). Without
        # this, .lower() on an int raises AttributeError and kills the whole
        # rehearsal session. Gate-unblock: main's shared normalize_command does
        # NOT strip leading slashes and core is frozen, so slash-prefixed names
        # stay unrecognized on both paths (no simulator-only affordance).
        command = str(item.get("command", "")).lower()
        command = normalize_command(command)

        # Issue #277: no per-command user-role row on the structured path
        # either — production persists only assistant outcome rows, so every
        # extra YOU row would consume max_past_actions budget twice as fast
        # in rehearsal and diverge the rebuilt world.

        if embedded_mode and command and command not in _RECOGNIZED_EMBEDDED_COMMANDS:
            # Issue #580: the runner rejects an embedded unknown name with
            # the shared Unknown-command error; _dispatch must emit the same
            # instead of silently dropping the block. Consumed, so the
            # surrounding prose is dropped per #509 like any consumed block.
            err = _unknown_command_error(command)
            results.append(err)
            if past_actions_svc:
                past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                )
            continue

        if not command:
            handler_result = _handle_input(
                json.dumps(item), services, agent_id, agent=agent,
                alarm_notification=_get_alarm())
            results.append(handler_result)
            if past_actions_svc:
                pa_record = input_past_action(handler_result)
                past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(pa_record), time_svc=time_svc,
                )
            continue

        if command in ("open",):
            result = _handle_open(item, services, agent_id)
            if result:
                results.append({"type": "result", **_command_result("open", result)})
                if past_actions_svc:
                    pa = {k: v for k, v in result.items() if k != "interface"}
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(pa),
                        # Issue #253: match production's row provenance so both
                        # paths render the same HARNESS [<app>] role label.
                        app_id=result.get("app_id"), time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("close",):
            result = _handle_close(item, services, agent_id)
            if result:
                results.append({"type": "result", **_command_result("close", result)})
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(result), time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("context",):
            # Issue #525: build without persisting; the dispatch tail saves
            # the final world once.
            content = _ctx(persist=False)
            results.append({"type": "context", "content": content})
            # Issue #087: do not persist the full rebuilt context here. It is
            # itself re-included in every later context via __past_actions__, so
            # recording it duplicated the whole world into history on each
            # observation and compounded bloat across turns. Record only a
            # compact acknowledgement; the full text is still returned above.
            _record_observation(context_observation(content))
        elif command in ("tabs",):
            tabs = services["app_tab_mgr"].list_open_apps(agent_id)
            data = [
                {"tab_id": t.id, "app_id": t.app_id, "tab_label": t.tab_label,
                 "is_persistent": t.is_persistent}
                for t in tabs
            ]
            results.append({"type": "result", "command": "tabs", "data": data})
            if past_actions_svc:
                past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(tabs_observation(data)), time_svc=time_svc,
                )
        elif command in ("apps",):
            # Issue #490: show the agent's usable set, not the global
            # registry — the agent's own [Available Apps] tab and the execute
            # gate both use list_enabled_agent_apps(agent_id), so the
            # observation must agree or rehearsal misleads. Metadata still
            # comes from the registry join, exactly like the tab renderer.
            agent_app_mgr = services.get("agent_app_mgr")
            if agent_app_mgr is not None:
                registry = services["app_registry"]
                data = []
                for r in agent_app_mgr.list_enabled_agent_apps(agent_id):
                    app = registry.get_app(r.app_id)
                    data.append({
                        "app_id": r.app_id,
                        "name": (app.name if app else r.app_id),
                        "description": (app.description if app else ""),
                        "icon": (app.icon if app else ""),
                    })
            else:
                apps = services["app_registry"].list_available_apps()
                data = [
                    {"app_id": a.app_id, "name": a.name, "description": a.description, "icon": a.icon}
                    for a in apps
                ]
            results.append({"type": "result", "command": "apps", "data": data})
            if past_actions_svc:
                past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(apps_observation(data)), time_svc=time_svc,
                )
        elif command in ("execute", "run"):
            app_id = item.get("app_id", "")
            # Issue #485: coerce through the shared helper (as the open path
            # does since #207) so a non-string id takes the bounded denial
            # path below instead of raising AttributeError on .startswith.
            app_id = _coerce_app_id(app_id)
            action = item.get("action", item.get("params", {}))
            if not isinstance(action, dict):
                action = {}
            # Same sanitizer as AgentRunner._do_execute — a model-supplied
            # harness key must not survive setdefault (issue #107).
            action = _strip_reserved_action_keys(action)

            action["agent_id"] = agent_id
            tab_label = item.get("tab_label")
            if tab_label:
                action["_tab_label"] = tab_label

            agent_app_mgr = services.get("agent_app_mgr")
            if agent_app_mgr is not None and (app_id is None or not app_id.startswith("__")):
                record = agent_app_mgr.get_agent_app(agent_id, app_id)
                if record is None or not record.is_enabled:
                    err = error_result(f"App '{app_id}' is not installed or not enabled for this agent")
                    results.append({"type": "error", "data": err, "app_id": app_id})
                    if past_actions_svc:
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(err), app_id=app_id,
                            time_svc=time_svc,
                        )
                    results.append({"type": "context", "content": _ctx(persist=False)})
                    continue
                if record.config:
                    try:
                        config = json.loads(record.config)
                        action["_app_config"] = config
                    except (json.JSONDecodeError, TypeError):
                        pass

            handler = services["app_tab_mgr"]._handlers.get(app_id)
            if handler is None:
                err = error_result(f"No handler registered for app: {app_id}")
                results.append({"type": "error", "data": err, "app_id": app_id})
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(err), app_id=app_id,
                        time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
            else:
                try:
                    result = handler.execute(action)
                except Exception as exc:
                    # Mirror the runner (issue #047): isolate handler faults so
                    # the human's observe loop stays intact. Surface a compact
                    # error result + refreshed context, and skip tab operations
                    # because no valid handler result was produced.
                    logger.exception("Handler for app '%s' raised during execute", app_id)
                    err_msg = f"{type(exc).__name__}: {exc}"
                    if len(err_msg) > 300:
                        err_msg = err_msg[:297] + "..."
                    result = {
                        "success": False,
                        "error": f"handler exception: {err_msg}",
                        "app_id": app_id,
                    }
                    results.append({"type": "result", **_command_result("execute", result, app_id=app_id)})
                    if past_actions_svc:
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(result),
                            app_id=app_id, summary="execute_handler_exception", time_svc=time_svc,
                        )
                    results.append({"type": "context", "content": _ctx(persist=False)})
                else:
                    # Issue #582: mirror the runner — a handler that returns
                    # a non-dict (None/list/str) instead of raising is the
                    # same bounded observable error on both paths. Skip tab
                    # operations from a result that was never produced and
                    # keep the session alive.
                    if not isinstance(result, dict):
                        result = {
                            "success": False,
                            "error": f"handler returned non-dict result: {type(result).__name__}",
                            "app_id": app_id,
                        }
                        results.append({"type": "error", "data": result, "app_id": app_id})
                        if past_actions_svc:
                            past_actions_svc.record_action(
                                agent_id, "assistant", json.dumps(result),
                                app_id=app_id, summary="execute_handler_exception", time_svc=time_svc,
                            )
                        results.append({"type": "context", "content": _ctx(persist=False)})
                    else:
                        results.append({"type": "result", **_command_result("execute", result, app_id=app_id)})
                        _dropped, _app_wait = _process_tab_operations(result, services, agent_id)
                        # Issue #507: mirror production — a dropped tab update
                        # is observable in the in-turn result, not silent.
                        if _dropped:
                            result["_dropped_tab_updates"] = _dropped
                        # Issue #313: mirror the production turn pause for the
                        # app-emitted primitive with the same outcome shape as
                        # the `wait` command, so the human can step through it.
                        if _app_wait is not None:
                            result["_wait_seconds"] = _app_wait
                            _waited = {"status": "finished_waiting", "duration_seconds": _app_wait}
                            results.append({"type": "result", "command": "wait", "data": _waited})
                            if past_actions_svc:
                                past_actions_svc.record_action(
                                    agent_id, "assistant", json.dumps(_waited), time_svc=time_svc,
                                )
                        if past_actions_svc:
                            # Issue #169: call the same get_action_summary() hook the
                            # production runner calls, so the human-visible past
                            # actions are identical in both dispatch paths. The
                            # default returns the magic key; a buggy override is
                            # isolated rather than crashing the observe loop.
                            try:
                                summary = handler.get_action_summary(action, result)
                            except Exception:
                                logger.exception(
                                    "get_action_summary() failed for app '%s'", app_id
                                )
                                summary = None
                            if summary is None:
                                summary = result.get("past_action_summary")
                            try:
                                from apps._lib.output import compact_for_past_action
                                pa_content = json.dumps(compact_for_past_action(result))
                            except Exception:
                                pa_content = json.dumps({"app_id": app_id, "success": result.get("success"), "summary": summary})
                            past_actions_svc.record_action(
                                agent_id, "assistant", pa_content,
                                app_id=app_id, summary=summary, time_svc=time_svc,
                            )
                        results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("config",):
            new_max = item.get("max_past_actions")
            if new_max is None:
                err = error_result("max_past_actions required for config command")
                results.append({"type": "error", "data": err})
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                    )
                # Issue #480: a rejection still refreshes the in-turn context
                # (production rebuilds + saves at end of turn), so the human
                # sees the rejection row immediately. Persistence of the final
                # world happens once at the dispatch tail (issue #525).
                results.append({"type": "context", "content": _ctx(persist=False)})
            else:
                try:
                    new_max = int(new_max)
                except (ValueError, TypeError):
                    new_max = -1
                range_error = past_actions_error(new_max)
                if range_error:
                    # Same shared range check the production runner uses, so
                    # oversized values are rejected identically in both paths
                    # and cannot inflate every rebuilt context (issue #058).
                    err = error_result(range_error)
                    results.append({"type": "error", "data": err})
                    if past_actions_svc:
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                        )
                    # Issue #480: rejection refresh (see missing-value branch).
                    results.append({"type": "context", "content": _ctx(persist=False)})
                elif not acc:
                    err = error_result("Agent not allowed to change max_past_actions")
                    results.append({"type": "error", "data": err})
                    if past_actions_svc:
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                        )
                    # Issue #480: rejection refresh (see missing-value branch).
                    results.append({"type": "context", "content": _ctx(persist=False)})
                else:
                    services["agent_mgr"].update_agent(agent_id, max_past_actions=new_max)
                    if agent is not None:
                        agent.max_past_actions = new_max
                    max_pa = new_max
                    result = {"status": "updated", "max_past_actions": new_max}
                    results.append({"type": "result", "command": "config", "data": result})
                    if past_actions_svc:
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(result), time_svc=time_svc,
                        )
                    results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("set_time",):
            # Issue #334: the rehearsal path for a clock jump. Delegates to
            # the shared TimeService (validation: #303/#505) and records one
            # bounded outcome row — byte-identical in shape to the production
            # runner's set_time branch above.
            if time_svc is None:
                err = service_unavailable_error("time")
                results.append({"type": "error", "data": err})
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
            else:
                real_epoch = item.get("real_epoch")
                agent_epoch = item.get("agent_epoch")
                ratio_val = item.get("ratio")
                if real_epoch is None and agent_epoch is None and ratio_val is None:
                    err = error_result(
                        "At least one field required: real_epoch, agent_epoch, ratio")
                    results.append({"type": "error", "data": err})
                    if past_actions_svc:
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                        )
                    # Issue #480: a rejection still refreshes the in-turn
                    # context so the human sees the rejection row immediately.
                    results.append({"type": "context", "content": _ctx(persist=False)})
                else:
                    ratio_ok = True
                    if ratio_val is not None:
                        # Mirror the REST route's float() coercion so a numeric
                        # string is accepted identically on both command paths.
                        try:
                            ratio_val = float(ratio_val)
                        except (TypeError, ValueError):
                            ratio_ok = False
                    if not ratio_ok:
                        err = error_result("Ratio must be a number")
                        results.append({"type": "error", "data": err})
                        if past_actions_svc:
                            past_actions_svc.record_action(
                                agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                            )
                        results.append({"type": "context", "content": _ctx(persist=False)})
                    else:
                        try:
                            cfg = time_svc.set_config(
                                real_epoch=real_epoch,
                                agent_epoch=agent_epoch,
                                ratio=ratio_val,
                            )
                        except (TypeError, ValueError) as exc:
                            err = error_result(str(exc) or "Invalid time config")
                            results.append({"type": "error", "data": err})
                            if past_actions_svc:
                                past_actions_svc.record_action(
                                    agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                                )
                        else:
                            result = {
                                "success": True,
                                "real_epoch": cfg.real_epoch,
                                "agent_epoch": cfg.agent_epoch,
                                "ratio": cfg.ratio,
                            }
                            results.append({"type": "result", "command": "set_time", "data": result})
                            if past_actions_svc:
                                past_actions_svc.record_action(
                                    agent_id, "assistant", json.dumps(result), time_svc=time_svc,
                                )
                        results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("create_note",):
            if not notes_manager:
                err = service_unavailable_error("notes")
                results.append({"type": "error", "data": err})
            else:
                # Issue #118: mirror AgentRunner's str coercion of note
                # payload values so identical JSON leaves identical state.
                # Issue #251: bound the stored title like tab labels; #258:
                # clamp the lifetime ceiling so notes cannot be made immortal.
                title = _truncate_note_title(item.get("title", ""))
                content = str(item.get("content", "") or "")
                max_int = _clamp_note_lifetime(item.get("max_interactions", 10))
                note_id = notes_manager.create_note(agent_id, title=title, content=content, max_interactions=max_int)
                services["app_tab_mgr"].open_app(
                    agent_id, "__note__",
                    tab_label=title or "untitled",
                    params={"note_id": note_id, "agent_id": agent_id},
                    is_persistent=False,
                )
                result = _note_result("created", note_id)
                results.append({"type": "result", "command": "create_note", "data": result})
                # Issue #493: mirror the runner — a successful note mutation
                # leaves one compact cause row (no title/body).
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(result),
                        app_id="__notes__", time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("edit_note",):
            if not notes_manager:
                err = service_unavailable_error("notes")
                results.append({"type": "error", "data": err})
            else:
                note_id = item.get("note_id", "")
                # Issue #192: mirror AgentRunner's str() coercion so a non-string
                # id (dict/list/int) cannot reach the SQLite bind and kill the
                # human's rehearsal session. A coerced id simply matches no note,
                # exactly like production. Only successes record a cause row (#493).
                if note_id is not None:
                    note_id = str(note_id)
                # A missing ``content`` means "no edit" in the runner (it guards
                # on ``content is None``). Defaulting to "" here used to erase the
                # note body and still apply a title-only change (#127).
                content = item.get("content")
                title = item.get("title")
                if content is None:
                    pass  # no-op, including the title — matches AgentRunner
                elif not note_id:
                    err = {"error": "note_id required for edit_note"}
                    results.append({"type": "error", "data": err})
                else:
                    # Issue #144: owner-scoped read — a foreign id looks
                    # exactly like an unknown id (same "not found" error).
                    note = notes_manager.get_note(note_id, agent_id)
                    if note is None:
                        err = {"error": f"Note '{note_id}' not found"}
                        results.append({"type": "error", "data": err})
                    else:
                        # Issue #118: runner str-coerces edit content. Issue
                        # #251: bound the stored title identically on both
                        # paths (None still means "don't change").
                        notes_manager.update_note(note_id, content=str(content), title=(_truncate_note_title(title) if title is not None else None), agent_id=agent_id)
                        result = _note_result("updated", note_id)
                        results.append({"type": "result", "command": "edit_note", "data": result})
                        # Issue #493: mirror the runner's cause row.
                        if past_actions_svc:
                            past_actions_svc.record_action(
                                agent_id, "assistant", json.dumps(result),
                                app_id="__notes__", time_svc=time_svc,
                            )
                        results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("reset_note_lifetime",):
            if not notes_manager:
                err = service_unavailable_error("notes")
                results.append({"type": "error", "data": err})
            else:
                note_id = item.get("note_id", "")
                # Issue #192: mirror AgentRunner's str() coercion so a non-string
                # id (dict/list/int) cannot reach the SQLite bind and kill the
                # human's rehearsal session. A coerced id simply matches no note,
                # exactly like production. Only successes record a cause row (#493).
                if note_id is not None:
                    note_id = str(note_id)
                # Gate-unblock: main's runner requires an explicit
                # max_interactions and ignores the command when it is absent —
                # no #112-style default while core is frozen.
                max_int = item.get("max_interactions")
                if max_int is not None:
                    # Issue #137: same coercion as AgentRunner — an invalid
                    # value becomes None and the command is consumed as a no-op
                    # instead of reaching the SQLite bind or notes handler.
                    # Issue #258: clamp the ceiling so lifetimes cannot be
                    # made immortal.
                    try:
                        max_int = min(int(max_int), _NOTE_MAX_INTERACTIONS_CAP)
                    except (TypeError, ValueError):
                        max_int = None
                if max_int is None:
                    pass  # no-op, matches AgentRunner's guard
                elif not note_id:
                    err = {"error": "note_id required for reset_note_lifetime"}
                    results.append({"type": "error", "data": err})
                else:
                    # Issue #144: owner-scoped read (see edit_note above).
                    note = notes_manager.get_note(note_id, agent_id)
                    if note is None:
                        err = {"error": f"Note '{note_id}' not found"}
                        results.append({"type": "error", "data": err})
                    else:
                        notes_manager.extend_note(note_id, max_interactions=max_int, agent_id=agent_id)
                        result = _note_result("extended", note_id, max_interactions=max_int)
                        results.append({"type": "result", "command": "reset_note_lifetime", "data": result})
                        # Issue #493: mirror the runner's cause row.
                        if past_actions_svc:
                            past_actions_svc.record_action(
                                agent_id, "assistant", json.dumps(result),
                                app_id="__notes__", time_svc=time_svc,
                            )
                        results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("delete_note",):
            if not notes_manager:
                err = service_unavailable_error("notes")
                results.append({"type": "error", "data": err})
            else:
                note_id = item.get("note_id", "")
                # Issue #192: mirror AgentRunner's str() coercion so a non-string
                # id (dict/list/int) cannot reach the SQLite bind and kill the
                # human's rehearsal session. A coerced id simply matches no note,
                # exactly like production. Only successes record a cause row (#493).
                if note_id is not None:
                    note_id = str(note_id)
                if not note_id:
                    err = {"error": "note_id required for delete_note"}
                    results.append({"type": "error", "data": err})
                else:
                    # Issue #144: owner-scoped read (see edit_note above).
                    note = notes_manager.get_note(note_id, agent_id)
                    if note is None:
                        err = {"error": f"Note '{note_id}' not found"}
                        results.append({"type": "error", "data": err})
                    else:
                        notes_manager.delete_note(note_id, agent_id=agent_id)
                        for tab in services["app_tab_mgr"].list_open_apps(agent_id):
                            if tab.app_id == "__note__":
                                import json as _j
                                try:
                                    tp = _j.loads(tab.params) if tab.params else {}
                                except (ValueError, TypeError):
                                    continue
                                if tp.get("note_id") == note_id:
                                    try:
                                        services["app_tab_mgr"].close_tab(tab.id, agent_id=agent_id)
                                    except ValueError:
                                        pass
                        result = _note_result("deleted", note_id)
                        results.append({"type": "result", "command": "delete_note", "data": result})
                        # Issue #493: mirror the runner's cause row.
                        if past_actions_svc:
                            past_actions_svc.record_action(
                                agent_id, "assistant", json.dumps(result),
                                app_id="__notes__", time_svc=time_svc,
                            )
                        results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("list_notes",):
            # Issue #457: mirror the runner's bounded list_notes payload so
            # the truncation marker's recovery path works in rehearsal too.
            if not notes_manager:
                err = service_unavailable_error("notes")
                results.append({"type": "error", "data": err})
            else:
                result = notes_manager.list_notes_command_payload(agent_id)
                results.append({"type": "result", "command": "list_notes", "data": result})
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(result),
                        app_id="__notes__", time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("write_diary",):
            if not diary_svc:
                err = service_unavailable_error("diary")
                results.append({"type": "error", "data": err})
            else:
                # Issue #118: the runner str-coerces diary content and skips
                # the write entirely when content is absent. Bind raw values
                # here used to crash (list/dict) or store '1'/'0' (bool) and
                # appended an empty entry on a missing value.
                content = item.get("content")
                if content is None:
                    results.append({"type": "context", "content": _ctx(persist=False)})
                else:
                    result = diary_svc.append_diary(agent_id, str(content), time_svc=time_svc)
                    results.append({"type": "result", "command": "write_diary", "data": result})
                    if past_actions_svc:
                        # Issue #164: match AgentRunner's diary provenance so
                        # both paths render the same [__diary__] role label in
                        # the rebuilt __past_actions__ tab.
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(result),
                            app_id="__diary__", time_svc=time_svc,
                        )
                    results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("list_diary",):
            if not diary_svc:
                err = service_unavailable_error("diary")
                results.append({"type": "error", "data": err})
            else:
                date = item.get("date")
                # Issue #203: both paths call the same DiaryService helper, so
                # the count cap, the #073 per-entry truncation and the
                # total_count/truncated flags cannot drift between the human
                # rehearsal and a production run.
                result = diary_svc.list_diary_command_payload(agent_id, date=date)
                results.append({"type": "result", "command": "list_diary", "data": result})
                if past_actions_svc:
                    # Issue #164: same [__diary__] role label as AgentRunner.
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(result),
                        app_id="__diary__", time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("set_alarm",):
            if not alarm_svc:
                err = service_unavailable_error("alarm")
                results.append({"type": "error", "data": err})
            else:
                alarm_time = item.get("time", "")
                # Issue #148: coerce via the shared normalizer first, so a
                # dict/list message can no longer abort rehearsal at the
                # SQLite bind. The #102 length clamp below stays separate and
                # unchanged.
                message = _normalize_alarm_message(item.get("message", ""))
                if isinstance(message, str):
                    message = message[:MAX_ALARM_MESSAGE_CHARS]
                time_type = _normalize_time_type(item.get("time_type", "agent"))
                if not alarm_time:
                    err = error_result("time required for set_alarm")
                    results.append({"type": "error", "data": err})
                    # Issue #155: match AgentRunner's _record_command_outcome —
                    # the rejected command is still an observable assistant past
                    # action even though the raw JSON block stays unconsumed.
                    if past_actions_svc:
                        past_actions_svc.record_action(
                            agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                        )
                    # Issue #480: rejection refresh, mirroring the config
                    # rejection branches above.
                    results.append({"type": "context", "content": _ctx(persist=False)})
                else:
                    # Issue #172: share the runner's str coercion so a
                    # non-string `time` raises ValueError rather than the raw
                    # TypeError that used to kill the rehearsal session, then
                    # surface the failure as an observable error result.
                    alarm_time = _normalize_alarm_time(alarm_time)
                    try:
                        alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
                    except (TypeError, ValueError):
                        err = error_result(f"Invalid time format: {alarm_time}")
                        # Issue #422: no "command" label here — every other
                        # simulator error result carries only {"type","data"},
                        # and the runner's mirror branch stamps the error kind.
                        results.append({"type": "error", "data": err})
                        if past_actions_svc:
                            past_actions_svc.record_action(agent_id, "assistant", json.dumps(err), time_svc=time_svc)
                        results.append({"type": "context", "content": _ctx(persist=False)})
                    else:
                        if alarm_id:
                            result = {"success": True, "alarm_id": alarm_id, "time": alarm_time, "message": message}
                            results.append({"type": "result", "command": "set_alarm", "data": result})
                        else:
                            err = error_result(PAST_ALARM_ERROR)
                            results.append({"type": "error", "data": err})
                        if past_actions_svc:
                            past_actions_svc.record_action(agent_id, "assistant", json.dumps(result if alarm_id else err), time_svc=time_svc)
                        results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("acknowledge_alarm",):
            if not alarm_svc:
                err = service_unavailable_error("alarm")
                results.append({"type": "error", "data": err})
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
            else:
                alarm_id = item.get("alarm_id")
                result = None
                err = None
                if alarm_id is None:
                    err = error_result("alarm_id required")
                    results.append({"type": "error", "data": err})
                else:
                    # Issue #139: match AgentRunner — str-coerce every non-None
                    # id before the SQLite bind. A raw list/dict used to raise
                    # sqlite3.ProgrammingError and abort the human rehearsal.
                    alarm_id = str(alarm_id)
                    # Issue #145: only the owning agent can acknowledge; a foreign
                    # id behaves exactly like an unknown id (same error shape).
                    if alarm_svc.acknowledge_alarm(alarm_id, agent_id):
                        result = {"success": True, "alarm_id": alarm_id, "status": "acknowledged"}
                        results.append({"type": "result", "command": "acknowledge_alarm", "data": result})
                        # Issue #248: the row is gone — re-render the banner
                        # from current DB state so later contexts in this batch
                        # (and the saved snapshot) no longer ring for it.
                        _banner[0] = render_alarm_notification(
                            alarm_svc, agent_id, alarm_fresh_ids)
                    else:
                        err = error_result(f"Alarm '{alarm_id}' not found")
                        results.append({"type": "error", "data": err})
                if past_actions_svc:
                    payload = result if result is not None else err
                    if payload is None:
                        payload = {"error": "Unknown acknowledge_alarm outcome"}
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(payload), time_svc=time_svc,
                    )
                results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("wait",):
            # Issue #189: one finite-positive predicate shared with AgentRunner.
            # NaN/Infinity are rejected here too (a bare NaN used to slip past
            # `duration <= 0` and be written into past actions as invalid JSON).
            duration = is_positive_duration(item.get("duration", 0))
            if duration is None:
                err = error_result("duration must be a positive number")
                results.append({"type": "error", "data": err})
                # Issue #187: match AgentRunner's _record_command_outcome —
                # a rejected wait is still an observable assistant past action,
                # so a human rehearsing the turn sees the same future world.
                # The successful-wait row below stays unchanged.
                if past_actions_svc:
                    past_actions_svc.record_action(
                        agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                    )
            else:
                result = {"status": "finished_waiting", "duration_seconds": duration}
                results.append({"type": "result", "command": "wait", "data": result})
                if past_actions_svc:
                    past_actions_svc.record_action(agent_id, "assistant", json.dumps(result), time_svc=time_svc)
            results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("wait_until",):
            target = item.get("time", "")
            payload = None
            is_error = True
            if not target:
                payload = error_result("time required for wait_until")
            else:
                # Issue #197: apply the same coercion AgentRunner uses before
                # fromisoformat; the falsy guard above stays ahead of it so
                # 0 / "" / [] still take the shared "time required" branch.
                target = _coerce_time_value(target)
                try:
                    _dt = __import__('datetime')
                    time_type = _normalize_time_type(item.get("time_type", "agent"))
                    target_dt = _dt.datetime.fromisoformat(target)
                    if time_type == "agent" and time_svc is not None:
                        now = time_svc.now()
                        if target_dt.tzinfo is None:
                            target_dt = target_dt.replace(tzinfo=now.tzinfo or _dt.timezone.utc)
                        if now.tzinfo is None:
                            now = now.replace(tzinfo=target_dt.tzinfo or _dt.timezone.utc)
                        diff_agent = (target_dt - now).total_seconds()
                        ratio = float(time_svc.get_ratio() or 1.0)
                        diff = diff_agent / ratio if ratio > 0 else diff_agent
                    else:
                        now = _dt.datetime.now(_dt.timezone.utc)
                        if target_dt.tzinfo is None:
                            target_dt = target_dt.replace(tzinfo=_dt.timezone.utc)
                        diff = (target_dt - now).total_seconds()
                    if diff > 0:
                        payload = {"status": "finished_waiting", "duration_seconds": diff, "until": target}
                        is_error = False
                    else:
                        payload = error_result(PAST_WAIT_UNTIL_ERROR)
                except Exception:
                    payload = error_result(f"Invalid time format: {target}")
            if is_error:
                results.append({"type": "error", "data": payload})
            else:
                results.append({"type": "result", "command": "wait_until", "data": payload})
            if past_actions_svc and payload is not None:
                past_actions_svc.record_action(agent_id, "assistant", json.dumps(payload), time_svc=time_svc)
            results.append({"type": "context", "content": _ctx(persist=False)})
        elif command in ("help",):
            help_data = help_catalog()
            results.append({"type": "help", "commands": help_data})
            if past_actions_svc:
                # Issue #084: pair the user's `help` with an assistant action,
                # but persist only a small marker. The full catalog is already
                # in this turn's result; replaying every usage string in the
                # past-actions tab on every later turn is pure context bloat.
                past_actions_svc.record_action(
                    agent_id, "assistant",
                    json.dumps(help_observation(len(help_data))),
                    time_svc=time_svc,
                )
        elif command in ("quit", "exit"):
            results.append({"type": "quit"})
        else:
            # Issue #580: one shared builder with the runner's new
            # unknown-command branch, so the rejection is byte-identical.
            err = _unknown_command_error(command)
            results.append(err)
            if past_actions_svc:
                past_actions_svc.record_action(
                    agent_id, "assistant", json.dumps(err), time_svc=time_svc,
                )

    # Issue #525: persist the final world exactly once per dispatch. The
    # per-command _ctx() calls above build observation panels without
    # touching the DB; this single save covers the whole batch (including
    # rejection branches that emit an in-turn context but used to leave
    # last_context stale — issue #480). Re-resolve flags so a mid-batch
    # config update is reflected in what is saved. _peek_alarm (not _get_alarm)
    # so a turn that displayed nothing fires nothing (issue #289). The save
    # is skipped entirely when no context was emitted: a pure-observation
    # dispatch (tabs/apps/help/unknown) must not create system tabs or write
    # snapshots as a side effect, matching the pre-batch contract.
    if _ctx_called:
        _context(
            agent_id, services["app_tab_mgr"],
            notes_manager=notes_manager,
            agent_mgr=services.get("agent_mgr"),
            alarm_notification=_peek_alarm(),
            **_context_kwargs_from_agent(agent),
        )

    if past_actions_svc:
        past_actions_svc.trim_actions(agent_id, max_pa)

    return results


def simulation_main() -> None:
    use_encryption = _detect_encryption()
    if use_encryption and not PYSQLCIPHER_AVAILABLE:
        print("Database appears encrypted but pysqlcipher3 is not installed.")
        print("Falling back to plain-text (will likely fail).")
        use_encryption = False

    if not DB_PATH.exists():
        print("No database found. Run 'python main.py -i' and initialize first.")
        sys.exit(1)

    services = _init_services(use_encryption=use_encryption)
    agent_mgr = services["agent_mgr"]
    app_tab_mgr = services["app_tab_mgr"]

    agents = agent_mgr.list_agents()
    if not agents:
        print("No agents found. Create one through the interactive CLI (-i).")
        sys.exit(1)

    # Issue #225: production refuses a paused agent's whole turn; refuse it at
    # selection too so the simulator never builds/prints that agent's context.
    if all(is_paused(a) for a in agents):
        print("All agents are paused — cannot execute. Resume an agent first.")
        sys.exit(1)

    print()
    print_banner(subtitle="Agent Simulator")
    print()

    agent = None
    while agent is None:
        try:
            for i, a in enumerate(agents):
                ref = a.model_ref or "no model"
                cw = a.context_window
                print(f"  {i+1}. {a.name} ({a.agent_id}, cw={cw}, model={ref})")

            choice = input("\nSelect agent (number): ").strip()
            idx = int(choice) - 1
            if 0 <= idx < len(agents):
                selected = agents[idx]
                if is_paused(selected):
                    print(f"\n{paused_error(selected.agent_id)}")
                    print("Select an active agent, or resume it first.")
                    continue
                agent = selected
            else:
                print("Invalid selection.")
        except (ValueError, EOFError, KeyboardInterrupt):
            print("Aborted.")
            sys.exit(1)

    agent_id = agent.agent_id
    # Issue #363: render the startup panel from the authoritative row, not the
    # record captured before selection (it may have been updated externally).
    agent = agent_mgr.get_agent(agent_id) or agent
    print()
    print(f"Selected: {agent.name} ({agent_id})")
    print()

    max_pa = clamp_max_past_actions(agent.max_past_actions if hasattr(agent, "max_past_actions") else 15)
    scw = agent.show_context_window if hasattr(agent, "show_context_window") else False
    cw = resolve_context_window(
        agent.context_window if hasattr(agent, "context_window") else 4096)
    acc = agent.agent_can_change_max_past_actions if hasattr(agent, "agent_can_change_max_past_actions") else False
    sn = agent.show_notes if hasattr(agent, "show_notes") else True
    sd = agent.show_diary if hasattr(agent, "show_diary") else True
    st = agent.show_time if hasattr(agent, "show_time") else True
    # Issue #484: collect the due-alarm banner exactly once for the startup
    # panel and reuse that same value for the first dispatched turn (production
    # collects once per run). Later turns collect normally.
    startup_alarm = collect_alarm_notification(services.get("alarm_svc"), agent_id)
    ctx = _context(
        agent_id, app_tab_mgr,
        max_past_actions=max_pa,
        show_context_window=scw,
        context_window=cw,
        agent_can_change_max_past_actions=acc,
        show_notes=sn,
        show_diary=sd,
        show_time=st,
        notes_manager=services.get("notes_manager"),
        agent_mgr=services.get("agent_mgr"),
        alarm_notification=startup_alarm,
    )
    agent_info = _oj({
        "type": "session",
        "agent": {"name": agent.name, "agent_id": agent.agent_id, "context_window": agent.context_window},
    }, indent=2)
    panel = Panel(
        Text(agent_info + "\n\n" + ctx),
        title="[bold cyan]Context Window[/bold cyan]",
        box=rich_box.ROUNDED,
        border_style="cyan",
        padding=(1, 2),
    )
    console.print(panel)

    # Issue #484: reuse the banner already collected for the startup panel on
    # the first dispatch only. When no alarm was due, pass None so the first
    # turn still collects (an alarm may have become due meanwhile).
    pending_alarm_banner = startup_alarm or None

    while True:
        try:
            raw = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not raw:
            continue

        results = _dispatch(raw, services, agent_id, agent=agent,
                            alarm_notification=pending_alarm_banner)
        pending_alarm_banner = None

        for r in results:
            if r.get("type") == "quit":
                return
            if r.get("command") in ("wait", "wait_until") and r.get("data", {}).get("status") == "finished_waiting":
                continue
            rtype = r.get("type", "")
            if rtype == "context":
                panel = Panel(
                    Text(r.get("content", "")),
                    title="[bold green]Context Window[/bold green]",
                    box=rich_box.ROUNDED,
                    border_style="green",
                    padding=(1, 2),
                )
            elif rtype == "help":
                text = _oj(r, indent=2).replace("\\n", "\n").replace('\\"', '"')
                panel = Panel(
                    Text(text),
                    title="[bold yellow]Help[/bold yellow]",
                    box=rich_box.ROUNDED,
                    border_style="yellow",
                    padding=(1, 2),
                )
            elif r.get("error"):
                text = _oj(r, indent=2).replace("\\n", "\n").replace('\\"', '"')
                panel = Panel(
                    Text(text),
                    title="[bold red]Error[/bold red]",
                    box=rich_box.ROUNDED,
                    border_style="red",
                    padding=(1, 2),
                )
            else:
                text = _oj(r, indent=2).replace("\\n", "\n").replace('\\"', '"')
                panel = Panel(
                    Text(text),
                    title="[bold cyan]Response[/bold cyan]",
                    box=rich_box.ROUNDED,
                    border_style="cyan",
                    padding=(1, 2),
                )
            console.print(panel)
