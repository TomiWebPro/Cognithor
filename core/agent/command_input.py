"""Shared command-input normalization (simulator <-> AgentRunner contract).

agent.md (Testing rules) makes the simulator the contract: ``_dispatch`` and
production ``AgentRunner`` must accept exactly the same command input forms.
Historically these three normalizations lived only in the simulator, so a
human could drive commands there that the runner silently ignored (issue #101).

This module is the single source of truth for those normalizations:

1. bare-key JSON quoting: ``{command: "wait", duration: 5}`` ->
   ``{"command": "wait", "duration": 5}``
2. shortcut-key objects: ``{"open_app": {"app_id": "x"}}`` ->
   ``{"command": "open", "app_id": "x"}``
3. command aliases: ``open_app`` -> ``open``, ``close_tab`` -> ``close``

Both ``sim_agent_service.simulator._dispatch`` and
``core.agent.runner.AgentRunner._handle_commands_in_order`` import these so the
accepted input set cannot drift again.
"""
from __future__ import annotations

import datetime
import json
import math
import os
import re
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from core.time.time_service import TimeService

# Top-level shortcut key -> (canonical command, value property). Kept identical
# to the simulator's original _SHORTCUTS table.
SHORTCUTS = {
    "open_app": ("open", "app_id"),
    "close_tab": ("close", "tab_id"),
    "hide_tab": ("hide", "tab_id"),
    "unhide_tab": ("unhide", "tab_id"),
    "list_apps": ("apps", None),
    "list_tabs": ("tabs", None),
    "context": ("context", None),
    "create_note": ("create_note", None),
    "edit_note": ("edit_note", None),
    "reset_note_lifetime": ("reset_note_lifetime", None),
    "delete_note": ("delete_note", None),
    "write_diary": ("write_diary", None),
    "list_diary": ("list_diary", None),
    "set_alarm": ("set_alarm", None),
    "acknowledge_alarm": ("acknowledge_alarm", None),
    "wait": ("wait", None),
    "wait_until": ("wait_until", None),
    "help": ("help", None),
    "quit": ("quit", None),
    "exit": ("quit", None),
}

# ``command`` field aliases (mirrors the simulator's command_aliases map).
COMMAND_ALIASES = {"open_app": "open", "close_tab": "close", "hide_tab": "hide", "unhide_tab": "unhide"}

# Canonical command names accepted on both dispatch paths (issues #579/#580).
#
# The production runner's ``recognized`` set and the simulator's embedded
# extractor (``_RECOGNIZED_EMBEDDED_COMMANDS``) both filter on this single
# definition so the accepted input set cannot drift again. Shortcut-key
# objects are rewritten by ``normalize_item`` *before* the membership test,
# and ``normalize_command`` maps aliases, so only canonical names appear here.
RECOGNIZED_COMMANDS = frozenset({
    "config", "set_time",
    "create_note", "edit_note", "reset_note_lifetime", "delete_note",
    "list_notes",
    "write_diary", "list_diary",
    "set_alarm", "acknowledge_alarm", "wait", "wait_until",
    "execute", "run", "open_app", "close_tab", "open", "close",
    "hide_tab", "unhide_tab", "hide", "unhide",
    # Issue #280: shared SHORTCUTS keys the runner executes (observation/REPL
    # commands). The simulator's embedded extractor must accept them too
    # (issue #579); whole-input dispatch handles quit/exit separately.
    "context", "tabs", "apps", "help", "quit", "exit",
})

# Issue #421: the agent name is prepended to every production prompt, so it
# gets one bounded identity line shared by both dispatch paths. The cap
# mirrors agents_service.cap_agent_name (duplicated, not imported, so this
# stdlib-only module stays dependency-free); already-stored long names are
# still capped at render time.
MAX_AGENT_NAME_CHARS = 120


def agent_identity_line(name, agent_id) -> str:
    """One compact ``agent=<name> id=<id>`` line, name bounded to 120 chars."""
    shown = name if isinstance(name, str) else ""
    if len(shown) > MAX_AGENT_NAME_CHARS:
        shown = shown[:MAX_AGENT_NAME_CHARS]
    return f"agent={shown} id={agent_id}"

_BARE_KEY_RE = re.compile(r'(\{|\,)\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*:')


def fix_json_keys(raw: str) -> str:
    """Quote bare JSON object keys so ``json.loads`` accepts model shorthand.

    Issue #246: the rewrite is string-aware — a ``,word:`` sequence inside a
    JSON string value (e.g. note content ``"hello,world: yes"``) is left
    untouched, while bare keys outside strings are still quoted. The
    ``in_string``/``escape`` scan mirrors :func:`parse_json_block`.
    """
    out: list[str] = []
    pos = 0
    in_string = False
    escape = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if in_string:
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch in '{,':
                m = _BARE_KEY_RE.match(raw, i)
                if m:
                    out.append(raw[pos:i])
                    out.append(f'{m.group(1)}"{m.group(2)}":')
                    pos = i = m.end()
                    continue
        i += 1
    out.append(raw[pos:])
    return "".join(out)


def unescape_input_quotes(raw: str) -> str:
    r"""Strip backslash escapes sitting directly before JSON structure quotes.

    Issue #232: a model (or a human rehearsing in the simulator) sometimes emits
    a whole command with every JSON quote escaped, e.g.
    ``{\"command\": \"wait\", \"duration\": 5}``. ``_dispatch`` has always
    removed those escapes before parsing a whole-input command, so it executed;
    production ``AgentRunner`` passed the raw text straight to the brace scanner,
    where each escaped quote left ``in_string`` open, the closing ``}`` was
    swallowed, and the block was silently skipped and recorded as free-form
    text. Defining the rewrite here — and calling it from both paths — keeps the
    accepted input set identical.

    Escaped quotes *inside* a JSON string value are deliberately left untouched:
    :func:`parse_json_block` already handles those on the original text, and
    blindly rewriting them here would turn a valid embedded ``execute`` action
    into malformed JSON.
    """
    return raw.replace('\\"', '"')


_VALID_JSON_ESCAPES = frozenset('"\\/bfnrtu')


def _repair_stray_backslashes(block: str) -> str:
    r"""Double backslashes JSON rejects, e.g. Windows paths in model text.

    A model writing ``{"path": "C:\\Users"}`` usually means the Windows path
    but emits ``C:\Users`` - ``\U`` is not a JSON escape, so the whole block used
    to be dropped. Every backslash followed by something JSON does not accept
    (or by ``u`` without four hex digits) is treated as a literal separator and
    doubled. Valid escapes stay untouched so ``\n`` content and ``\"`` quotes
    keep their meaning.
    """
    out: list[str] = []
    i = 0
    while i < len(block):
        ch = block[i]
        if ch != "\\" or i + 1 >= len(block):
            out.append(ch)
            i += 1
            continue
        nxt = block[i + 1]
        valid = nxt in _VALID_JSON_ESCAPES
        if valid and nxt == "u":
            valid = (i + 5 < len(block) and all(
                c in "0123456789abcdefABCDEF" for c in block[i + 2:i + 6]))
        if valid:
            out.append(ch)
            out.append(nxt)
            i += 2
        else:
            out.append("\\\\")
            i += 1
    return "".join(out)


def parse_json_block(text: str, start: int, *, fix_keys: bool = False) -> tuple[dict, int]:
    """Scan a brace-delimited JSON object from ``start``; return ``(obj, end)``.

    Single source of truth for the brace/string state machine shared by the
    production ``AgentRunner`` and the simulation ``_dispatch`` (issue #067).
    Both paths used to carry a near-identical copy of this scanner, so any fix
    to escaping, brace handling or error behavior had to be applied twice and
    could silently drift. ``end`` is the index just past the closing brace so
    callers can resume scanning for multiple embedded blocks.

    ``fix_keys`` preserves each path's historical behavior: the runner applied
    :func:`fix_json_keys` to the extracted block before ``json.loads`` while the
    simulator fed the raw block straight through. Keeping it as an explicit flag
    makes this a behavior-preserving refactor — neither path's accepted input
    changes, but the fragile scanning logic now lives in exactly one place.
    """
    depth = 0
    in_string = False
    escape = False
    i = start
    while i < len(text):
        ch = text[i]
        if in_string:
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    block = text[start:i + 1]
                    if fix_keys:
                        block = fix_json_keys(block)
                    try:
                        return json.loads(block), i + 1
                    except json.JSONDecodeError:
                        # Windows paths in model text (`C:\Users`) carry
                        # backslashes JSON rejects; repair before giving up.
                        return json.loads(_repair_stray_backslashes(block)), i + 1
            elif ch == '"':
                in_string = True
        i += 1
    raise ValueError("Unmatched opening brace")


def normalize_item(item: dict) -> dict:
    """Rewrite a shortcut-key object into a canonical ``{"command": ...}`` dict."""
    for key, (cmd, prop) in SHORTCUTS.items():
        if key in item:
            normalized = {"command": cmd}
            val = item[key]
            if isinstance(val, dict):
                normalized.update(val)
            if prop and val and not isinstance(val, dict):
                normalized[prop] = val
            for k, v in item.items():
                if k != key:
                    normalized[k] = v
            return normalized
    return item


def normalize_command(command: str) -> str:
    """Apply the shared ``command`` field aliases."""
    return COMMAND_ALIASES.get(command, command)


def target_from_raw(args: dict, key: str, *, default=""):
    """Resolve a command target from its named key or the ``_raw`` fallback.

    Issue #211: the simulator accepted a bare ``_raw`` value as the
    ``open``/``close`` target while ``AgentRunner`` read only ``app_id`` /
    ``tab_id``, so the same rehearsed command changed tabs in one path and not
    the other. One helper on the shared input-normalizer module makes both
    paths accept the identical target input form. A named key always wins;
    only the ``_raw`` fallback is stripped (the simulator's historical close
    behavior). ``default`` preserves each caller's original missing-target
    value.
    """
    value = args.get(key)
    if value:
        return value
    raw = args.get("_raw", default)
    return raw.strip() if isinstance(raw, str) else raw


APP_ID_MAX_CHARS = 120
APP_ID_TRUNCATION_SUFFIX = "... [truncated]"


def _cap_app_id(value: str) -> str:
    if len(value) > APP_ID_MAX_CHARS:
        return value[:APP_ID_MAX_CHARS - len(APP_ID_TRUNCATION_SUFFIX)] + APP_ID_TRUNCATION_SUFFIX
    return value


def coerce_app_id(value):
    """Return a usable string app id, or ``None`` for missing/invalid input.

    Issue #207: a model (esp. a small local one) may emit ``null``, ``false``
    or a non-string for an ``open`` command's ``app_id``. The production
    ``AgentRunner`` used to forward that raw value into
    ``AppTabManager.open_app``, where ``_is_system_app`` does
    ``app_id.startswith("__")`` and raises ``AttributeError`` — aborting the
    whole turn. The simulator's falsy short-circuit returned an observable
    "App 'None' not found" instead. Defining the coercion once on this shared
    input-normalizer module makes both paths reject the same inputs with the
    same bounded error payload (via :func:`app_not_found_error`), so neither a
    rehearsal nor a production run crashes on malformed app ids. Valid string
    ids pass through byte-for-byte, including system ids like ``__note__``.
    """
    if not isinstance(value, str) or not value:
        return None
    # Issue #316: model-controlled app ids are echoed into the
    # __past_actions__ role label every turn — bound at ingestion so an
    # oversized id cannot become durable per-turn bloat. Overlong ids can
    # never match the registry; only the denial path observes them.
    return _cap_app_id(value)


def coerce_tab_label(value):
    """Return a usable tab label: strings and None pass through, anything else becomes ``""``.

    Issue #485: a model (esp. a small local one) may emit ``null`` or a
    non-string for an ``open`` command's ``tab_label``. The production
    ``AgentRunner`` and the simulator forwarded the raw value into
    ``AppTabManager.open_app``, whose ``_cap_tab_label`` passes non-strings
    through, so the raw value reached the SQLite bind and raised
    ``ProgrammingError`` — aborting the whole turn on both paths (both
    ``_do_open_app`` and ``_handle_open`` catch only ``ValueError``).
    Defining the coercion once on this shared module makes both paths reject
    the same inputs with an observable outcome instead of crashing. ``None``
    (label omitted) passes through unchanged; only non-string non-None
    values become ``""``.
    """
    if value is None or isinstance(value, str):
        return value
    return ""


def is_positive_duration(value) -> Optional[float]:
    """Coerce to a finite positive float, or return None for any other value.

    Shared by the production ``AgentRunner`` and the simulation ``_dispatch``
    so a `wait` is accepted/rejected identically on both paths (issue #189).
    Python's ``json.loads`` accepts bare ``NaN`` / ``Infinity`` tokens, and the
    old predicates were not complements over NaN — the simulator's
    ``duration <= 0`` accepted it (then wrote a bare, invalid-JSON NaN into past
    actions) while the runner's ``wait_candidate > 0`` rejected it. Requiring
    ``math.isfinite`` on one predicate closes that hole without changing result
    shapes for ordinary durations.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number <= 0:
        return None
    return number


def coerce_time_value(value) -> str:
    """Coerce a model-supplied time to the string ``fromisoformat`` parses.

    Issue #197: production ``AgentRunner`` str-coerced a present non-string
    ``wait_until`` time while the simulator passed the raw value to
    ``datetime.fromisoformat`` (``TypeError`` -> "Invalid time format"), so a
    numeric date slept for hours in one path and was refused in the other.
    Defining the coercion once keeps the accepted input set identical; both
    callers guard falsy values *before* applying it.
    """
    return str(value)


def normalize_alarm_time(value) -> str:
    """Coerce a model-supplied alarm ``time`` to the string the time services parse.

    ``AlarmService.set_alarm`` feeds the value straight to
    ``datetime.fromisoformat``. The production runner str-coerced it while the
    simulator forwarded the raw value, so an int/list/dict time raised
    ``ValueError`` on one path and ``TypeError`` on the other — and the raw
    ``TypeError`` escaped the rehearsal dispatch entirely, killing the session
    (issue #172). Sharing the coercion makes the accepted input set identical;
    callers still guard falsy values before using it.
    """
    return coerce_time_value(value)


def normalize_time_type(value) -> str:
    """Normalize a ``time_type`` to the only two values the time services accept.

    Both ``AgentRunner`` and the simulator persist ``time_type`` to the same
    SQLite column via ``AlarmService``. A model-supplied bogus string (or a
    non-string value such as a list/dict) must be coerced to ``"agent"`` in
    *both* paths: the runner did this inline while the simulator passed the raw
    value straight through, so identical input produced divergent persisted
    state and a hostile non-string value could crash the SQLite bind in the
    rehearsal path (issue #125). Keeping the definition here makes that contract
    impossible to drift again.
    """
    return value if value in ("agent", "real") else "agent"


# Keys the harness owns on an ``execute`` action. A model-supplied action dict
# must never set these: ``agent_id`` scopes per-agent data, ``_tab_label`` and
# ``_app_config`` carry trusted dispatch state, and handlers treat any other
# underscore-prefixed key as harness-owned too (issue #107).
RESERVED_ACTION_KEYS = frozenset({"agent_id", "_tab_label", "_tab_label_explicit", "_app_config"})


def strip_reserved_action_keys(action: dict) -> dict:
    """Copy a model-supplied action/tab-param dict without harness-owned keys.

    ``AgentRunner._do_execute`` / the simulator ``execute`` branch call this
    before re-injecting trusted values with plain assignment (issue #107), and
    ``AgentRunner._do_open_app`` / the simulator ``open`` branch do the same for
    tab params (issue #146). Keeping the definition here (rather than
    duplicating it per dispatch path) preserves the simulator-as-contract
    requirement and prevents the two paths drifting apart.
    """
    return {
        key: value
        for key, value in action.items()
        if key not in RESERVED_ACTION_KEYS and not key.startswith("_")
    }


# Issue #364: output-state keys a model must never seed through ``open``.
# Handlers treat ``params["result"]`` as authoritative execution output, so a
# forged ``result`` on open renders a success that never ran and persists an
# unbounded body past every execute-time cap.
OPEN_FORGED_RESULT_KEYS = frozenset({"result", "last_result"})


def strip_open_forged_params(params) -> dict:
    """Strip harness-owned AND forged output-state keys from open params.

    Model-facing ``open`` paths (runner, simulator) and the ``open_app`` choke
    point call this instead of bare ``strip_reserved_action_keys`` (issue
    #364). Non-dict input becomes ``{}``; trusted non-model callers never pass
    ``result`` keys through ``open_app`` (they write execution output via
    ``_update_tabs``), so dropping them here loses no legitimate flow.
    """
    if not isinstance(params, dict):
        return {}
    cleaned = strip_reserved_action_keys(params)
    for key in OPEN_FORGED_RESULT_KEYS:
        cleaned.pop(key, None)
    return cleaned


# Bounds for the `config max_past_actions` command. The context is rebuilt every
# turn, so an unbounded history window inflates every prompt. Both the simulator
# (the contract) and the production runner enforce these from this single
# definition so the accepted range cannot drift (issue #058).
MIN_PAST_ACTIONS = 3
MAX_PAST_ACTIONS_CAP = 10000


def max_past_actions_cap() -> int:
    """Upper bound for the `max_past_actions` knob (E6c sweep: env-overridable).

    ``COGNITHOR_MAX_PAST_ACTIONS_CAP`` lets the defaults sweep run one arm per
    server process above the production 200 clamp. Unset env reproduces the
    production default exactly; invalid values fall back to it.
    """
    try:
        return max(MIN_PAST_ACTIONS, int(os.environ.get(
            "COGNITHOR_MAX_PAST_ACTIONS_CAP", MAX_PAST_ACTIONS_CAP)))
    except ValueError:
        return MAX_PAST_ACTIONS_CAP


def past_actions_error(value: int) -> Optional[str]:
    """Shared out-of-range error for a `config max_past_actions` value.

    ``value`` is the already int-coerced number, so both paths report the same
    message for the same input (including the legacy ``-1`` used for a
    non-numeric value). Returns ``None`` when the value is in range.
    """
    cap = max_past_actions_cap()
    if value < MIN_PAST_ACTIONS:
        return f"max_past_actions must be at least {MIN_PAST_ACTIONS}, got {value}"
    if value > cap:
        return f"max_past_actions must be at most {cap}, got {value}"
    return None


def clamp_max_past_actions(value, default: int = 15) -> int:
    """Effective bound for trimming / context assembly (defense in depth).

    Values already stored on an agent (e.g. by an older run or an admin path)
    are clamped here so they cannot re-inflate the rebuilt context even though
    the `config` command now refuses to write them.
    """
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(MIN_PAST_ACTIONS, min(number, max_past_actions_cap()))


def is_paused(agent) -> bool:
    """True when an agent's persisted status forbids executing a turn (#225).

    ``AgentRunner.run()`` and ``simulator._dispatch()`` must agree on this gate:
    a paused agent gets no turn advance, no context rebuild, no LLM call and no
    command dispatch. Keeping the predicate here stops the two paths drifting.
    """
    return getattr(agent, "status", "active") == "paused"


def paused_error(agent_id) -> str:
    """The single error message both paths emit for a refused paused turn."""
    return f"Agent {agent_id} is paused \u2014 cannot execute"


def note_result(action: str, note_id: str, **extra) -> dict:
    """Compact in-turn result ``data`` for a note command (issue #180).

    Both ``AgentRunner._handle_commands_in_order`` (as a ``command_results``
    entry) and ``sim_agent_service._dispatch`` (as a ``{"type":"result"}``
    payload) emit this same shape. Defining it once keeps the four note
    commands from drifting between the two paths again.
    """
    data = {"success": True, "type": "notes", "action": action, "note_id": note_id}
    data.update(extra)
    return data


def error_result(error: str, **extra) -> dict:
    """Bounded ``data`` payload for a rejected command's in-turn result (#239).

    The simulator wraps this as ``{"type":"error", "data": data}`` while the
    production runner wraps the identical dict as a ``command_results`` entry
    keyed by ``command="error"`` (the error "kind"). Keeping the payload's
    construction in one place means a human rehearsing a malformed command and
    an API observer reading a real run see the same bounded error, and the two
    paths cannot silently re-diverge on its shape.

    ``extra`` carries contextual fields (e.g. ``app_id``) that a caller may add
    beside the error string; both paths pass identical values.
    """
    data = {"error": error}
    data.update(extra)
    return data


def wait_duration_outcome(value) -> dict:
    """Build the observable result of a relative wait command."""
    duration = is_positive_duration(value)
    if duration is None:
        return error_result("duration must be a positive number")
    return {"status": "finished_waiting", "duration_seconds": duration}


def wait_until_outcome(target: str, time_type, time_svc: TimeService | None) -> dict:
    """Convert an absolute target into a real wait duration."""
    target_time = datetime.datetime.fromisoformat(target)
    if normalize_time_type(time_type) == "agent" and time_svc is not None:
        now = time_svc.now()
        if target_time.tzinfo is None:
            target_time = target_time.replace(tzinfo=now.tzinfo or datetime.timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=target_time.tzinfo or datetime.timezone.utc)
        duration = (target_time - now).total_seconds()
        ratio = float(time_svc.get_ratio() or 1.0)
        if ratio > 0:
            duration /= ratio
    else:
        now = datetime.datetime.now(datetime.timezone.utc)
        if target_time.tzinfo is None:
            target_time = target_time.replace(tzinfo=datetime.timezone.utc)
        duration = (target_time - now).total_seconds()

    if duration > 0:
        return {"status": "finished_waiting", "duration_seconds": duration, "until": target}
    return error_result("Target time is in the past")


def unknown_command_error(command: str) -> dict:
    """Bounded payload for a present-but-unrecognized ``command`` name (#580).

    The simulator's whole-input ``else`` branch already emits this exact shape
    (``{"error": ..., "type": "error"}``) and records it as an assistant past
    action. Production ``AgentRunner`` used to skip the block silently and let
    ``run()`` persist the raw JSON as a free-form ``summary="response"`` row.
    Defining the payload once keeps the observable rejection byte-identical on
    both paths, including slash-prefixed names (which ``normalize_command``
    deliberately leaves inert on both).
    """
    return {
        "error": f"Unknown command: {command}",
        "type": "error",
        "hint": (
            f"Use a valid top-level command (open_app, execute, input, close_tab, "
            f"hide_tab, unhide_tab, notes, diary, wait_duration, wait_until, set_alarm). "
            f'To run an app use {{"command": "execute", "app_id": "{command}", "action": {{...}}}}; '
            f'to run a shell command use execute with app_id="terminal".'
        ),
    }


def array_element_error(element) -> dict:
    """Bounded payload for a non-object element of a JSON-array batch (#439).

    The simulator consumes the scalar with this assistant past-action row
    instead of leaving its text in the residual; the runner mirrors it so no
    ``[,]``-style punctuation or scalar junk is ever persisted as free-form
    assistant history on either path.
    """
    return {"error": "Each item must be a JSON object", "raw": str(element)}


SERVICE_UNAVAILABLE_ERRORS = {
    "notes": "Notes manager not available",
    "diary": "Diary service not available",
    "alarm": "Alarm service not available",
    # Issue #334: the set_time command's absent-service rejection, shared so
    # both dispatch paths emit the identical bounded error.
    "time": "Time service not available",
}


def service_unavailable_error(service: str) -> dict:
    """Bounded error payload for a recognized command whose service is absent (#264).

    The simulator already emitted these exact strings while the production
    runner folded ``and self.<svc> is not None`` into its branch conditions, so
    the command was silently dropped and its raw JSON persisted as a free-form
    past action. Sharing the payload here means the runner's new explicit
    absence branches cannot drift from the simulator's existing ones.
    """
    return error_result(SERVICE_UNAVAILABLE_ERRORS[service])


def app_not_found_error(app_id) -> dict:
    """Bounded ``data`` for an unknown app (issue #229).

    The simulator pre-checks the registry and used to spell this error
    slightly differently from the ValueError raised by
    ``AppTabManager.open_app`` on the runner path. Sharing the payload means
    a human rehearsing an unknown app sees exactly what production reports.
    """
    return error_result(f"App '{app_id}' not found")


def open_result(tab_id: str, app_id: str, interface=None) -> dict:
    """Bounded ``data`` payload for a successful ``open`` (issue #229).

    Both ``AgentRunner._do_open_app`` and the simulator's ``_handle_open``
    used to build this dict inline. Defining it once keeps the in-turn
    observation identical when a tab opens on either path.
    """
    data = {"tab_id": tab_id, "app_id": app_id, "status": "opened"}
    if interface is not None:
        data["interface"] = interface
    return data


def close_result(tab_id: str) -> dict:
    """Bounded ``data`` payload for a successful ``close`` (issue #229)."""
    return {"tab_id": tab_id, "status": "closed"}


def hide_result(tab_id: str, hidden: bool) -> dict:
    """Bounded ``data`` payload for hide/unhide: reversible screen cleanup."""
    return {"tab_id": tab_id, "status": "hidden" if hidden else "visible"}


def command_result(command: str, data: dict, app_id=None) -> dict:
    """In-turn result entry shared by the runner and simulator (issue #229).

    The runner emits this shape directly in ``command_results``; the simulator
    adds its own ``type`` key around it (``{"type": "result", **entry}``).
    ``app_id`` is a top-level attribution key on ``execute`` results so an
    observer can tell which app produced a result without reading its payload.
    """
    entry = {"command": command, "data": data}
    if app_id is not None:
        entry["app_id"] = app_id
    return entry


# ---------------------------------------------------------------------------
# Observation command payloads (issue #280)
#
# ``SHORTCUTS`` advertises ``list_tabs``/``list_apps``/``context``/``help`` on
# both dispatch paths, and ``normalize_item`` rewrites them to canonical
# commands. The simulator executed them; the runner's ``recognized`` set did not
# include them, so the raw JSON leaked into __past_actions__. The builders below
# are shared so the in-turn result and the compact persisted acknowledgement
# cannot re-diverge.
# ---------------------------------------------------------------------------


def help_catalog() -> dict:
    """The single command catalog rendered by both ``help`` implementations."""
    return {
        "open": {"usage": '{"command": "open", "app_id": "...", "tab_label": "...", "params": {...}}', "description": "Open an app tab"},
        "close": {"usage": '{"command": "close", "tab_id": "..."}', "description": "Close a non-persistent tab"},
        "hide": {"usage": '{"command": "hide", "tab_id": "..."}', "description": "Hide a tab from the screen without closing it (reversible)"},
        "unhide": {"usage": '{"command": "unhide", "tab_id": "..."}', "description": "Restore a tab hidden with hide"},
        "context": {"usage": '{"command": "context"}', "description": "Show current context window"},
        "tabs": {"usage": '{"command": "tabs"}', "description": "List open tabs"},
        "apps": {"usage": '{"command": "apps"}', "description": "List available apps"},
        "execute": {"usage": '{"command": "execute", "app_id": "...", "action": {...}}', "description": "Execute an action on an app"},
        "config": {"usage": '{"command": "config", "max_past_actions": <number>}', "description": f"Change agent's max past actions limit (min {MIN_PAST_ACTIONS}, max {max_past_actions_cap()})"},
        "set_time": {"usage": '{"command": "set_time", "real_epoch": "<ISO datetime>", "agent_epoch": "<ISO datetime>", "ratio": <number>}', "description": "Set the simulated clock (at least one field required)"},
        "create_note": {"usage": '{"command": "create_note", "title": "...", "content": "..."}', "description": "Create a new note"},
        "edit_note": {"usage": '{"command": "edit_note", "note_id": "...", "content": "..."}', "description": "Edit note content"},
        "reset_note_lifetime": {"usage": '{"command": "reset_note_lifetime", "note_id": "...", "max_interactions": <number>}', "description": "Reset note lifetime (resets counter)"},
        "delete_note": {"usage": '{"command": "delete_note", "note_id": "..."}', "description": "Delete a note and close its tab"},
        "list_notes": {"usage": '{"command": "list_notes"}', "description": "List notes with full content"},
        "write_diary": {"usage": '{"command": "write_diary", "content": "..."}', "description": "Append to today's diary entry"},
        "list_diary": {"usage": '{"command": "list_diary", "date": "YYYY-MM-DD"}', "description": "List diary entries (omit date for all)"},
        "set_alarm": {"usage": '{"command": "set_alarm", "time": "<ISO datetime>", "message": "...", "time_type": "agent|real"}', "description": "Set an alarm"},
        "acknowledge_alarm": {"usage": '{"command": "acknowledge_alarm", "alarm_id": "..."}', "description": "Acknowledge a ringing alarm"},
        "wait": {"usage": '{"command": "wait", "duration": <seconds>}', "description": "Wait before next interaction"},
        "wait_until": {"usage": '{"command": "wait_until", "time": "<ISO datetime>", "time_type": "agent|real"}', "description": "Wait until a specific time"},
        "help": {"usage": '{"command": "help"}', "description": "Show this help"},
        "quit": {"usage": '{"command": "quit"}', "description": "Exit simulator"},
        "input": {"usage": '{"input": "..."} or plain text', "description": "Simulate agent receiving input"},
        "batch": {
            "usage": '[{"command": "open", "app_id": "<app_a>"}, {"command": "execute", "app_id": "<app_a>", "action": {"<param>": "<value>"}}, {"command": "execute", "app_id": "<app_b>", "action": {"<param>": "<value>"}}]',
            "description": "Multiple commands across one or more apps in a single turn (executed in order)",
        },
    }


def context_observation(content: str) -> dict:
    """Compact persisted acknowledgement for a ``context`` observation (#087/#280)."""
    return {
        "command": "context",
        "chars": len(content),
        "lines": content.count("\n") + 1,
        "compact": True,
    }


def tabs_observation(data: list) -> dict:
    """Compact persisted acknowledgement for a ``tabs`` observation (#247/#280).

    The full tab list is returned in-turn; persisting it duplicated the whole
    set into ``__past_actions__`` on every observation. Record only a count.
    """
    return {"command": "tabs", "count": len(data), "compact": True}


def apps_observation(data: list) -> dict:
    """Compact persisted acknowledgement for an ``apps`` observation (#247/#280).

    The full catalog (tens of KB with 74 apps) is returned in-turn; persisting
    it evicted real actions from the rolling history window. Record only a
    count.
    """
    return {"command": "apps", "count": len(data), "compact": True}


def help_observation(command_count: int) -> dict:
    """Compact persisted acknowledgement for a ``help`` observation (#084/#280)."""
    return {"command": "help", "command_count": command_count}


def scheduler_wake_observation(alarm_id: str) -> dict:
    """Compact persisted acknowledgement for a scheduler idle→active wake (#276).

    The ``AlarmScheduler`` flips agent status outside tabs; without a durable
    trace the transition is invisible in the simulator and never reaches the
    rebuilt world. Recording this row makes the wake observable through the
    shared ``__past_actions__`` tier on both dispatch paths.
    """
    return {"command": "wake", "alarm_id": alarm_id,
            "from": "idle", "to": "active", "compact": True}


# ---------------------------------------------------------------------------
# Command-less ``input`` form (issue #317)
# ---------------------------------------------------------------------------


def hidden_context_tabs(show_notes: bool, show_diary: bool) -> list[str]:
    """Persistent tabs hidden by the agent's visibility flags (#096)."""
    hidden = []
    if not show_notes:
        hidden.append("__notes__")
    if not show_diary:
        hidden.append("__diary__")
    return hidden


def input_command_payload(content: str, parsed, context: str,
                          hidden_tabs: list[str]) -> dict:
    """The simulator's ``_handle_input`` observation, built in one place.

    A JSON object with no ``command`` field is the advertised "simulate the
    agent receiving input" form. Both dispatch paths must observe it
    identically: the parsed input, the rebuilt context and the bounded list
    of hidden persistent tabs (#317).

    Issue #420: the payload used to also carry ``combined_payload``
    (``context + content``) — the full ~2-24 KB world twice in one result
    with no consumer anywhere in the repo. Only ``context`` is returned now.
    """
    return {
        "status": "received",
        "input": parsed,
        "context": context,
        "hidden_tabs": hidden_tabs,
    }


def input_past_action(payload: dict) -> dict:
    """Compact persisted acknowledgement for the ``input`` form (#317).

    Mirrors the simulator's historic projection: everything except the large
    ``context`` field, which is re-rendered by the rebuilt context on its
    own. (``combined_payload`` was removed in #420; the key is kept in the
    filter for backward compatibility with already-built payloads.)
    """
    return {k: v for k, v in payload.items()
            if k not in ("context", "combined_payload")}


# Bounds for model-supplied note fields (issues #251/#258).
#
# Both dispatch paths and the notes API router funnel through these so a single
# unbounded title or an immortal ``max_interactions`` cannot inflate every
# rebuilt context. The title cap mirrors ``_MAX_TAB_LABEL_CHARS`` (120) in
# ``core/app/app_manager.py``; the renderer truncates defensively too, so rows
# stored before this fix cannot bypass the input caps.
NOTE_TITLE_MAX_CHARS = 120
NOTE_TITLE_TRUNCATION_SUFFIX = "... [truncated]"
NOTE_MAX_INTERACTIONS_CAP = 100000


def truncate_note_title(value) -> str:
    """Bound a model-supplied note title to ``NOTE_TITLE_MAX_CHARS`` (#251)."""
    text = str(value or "")
    if len(text) <= NOTE_TITLE_MAX_CHARS:
        return text
    keep = NOTE_TITLE_MAX_CHARS - len(NOTE_TITLE_TRUNCATION_SUFFIX)
    return text[:keep] + NOTE_TITLE_TRUNCATION_SUFFIX


def parse_note_lifetime(value) -> int | None:
    """Coerce a supplied lifetime to the supported range."""
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return max(1, min(number, NOTE_MAX_INTERACTIONS_CAP))


def clamp_note_lifetime(value, default: int = NOTE_MAX_INTERACTIONS_CAP) -> int:
    lifetime = parse_note_lifetime(value)
    return default if lifetime is None else lifetime


def resolve_context_window(value):
    """Map only ``None`` to the 4096 default (issue #361).

    The service layer accepts a NULL cap. Production resolved explicit ``None``
    to 4096 while the simulator forwarded ``None`` into
    ``ContextWindowHandler`` (``None > 0`` -> TypeError), aborting rehearsal.
    An explicit ``0`` and positive caps pass through unchanged (#205).
    """
    return 4096 if value is None else value
