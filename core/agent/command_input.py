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
4. leading slash: ``"/wait"`` -> ``"wait"`` (issue #110) — previously only the
   simulator stripped it, so a human could drive slash-prefixed commands there
   that production silently ignored.

Both ``sim_agent_service.simulator._dispatch`` and
``core.agent.runner.AgentRunner._handle_commands_in_order`` import these so the
accepted input set cannot drift again.
"""
from __future__ import annotations

import json
import re
from typing import Optional

# Top-level shortcut key -> (canonical command, value property). Kept identical
# to the simulator's original _SHORTCUTS table.
SHORTCUTS = {
    "open_app": ("open", "app_id"),
    "close_tab": ("close", "tab_id"),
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
COMMAND_ALIASES = {"open_app": "open", "close_tab": "close"}

_BARE_KEY_RE = re.compile(r'(\{|\,)\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*:')


def fix_json_keys(raw: str) -> str:
    """Quote bare JSON object keys so ``json.loads`` accepts model shorthand."""
    return _BARE_KEY_RE.sub(r'\1"\2":', raw)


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
                    return json.loads(block), i + 1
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
    """Strip a leading ``/`` and apply the shared ``command`` field aliases.

    Callers pass a lowercased ``command`` field. Both the simulator's
    ``_dispatch`` and the production ``AgentRunner`` funnel through here, so a
    model-supplied slash-prefixed command (``"/wait"``, ``"/execute"``, ...) is
    recognized identically on both paths (issue #110). Keeping the slash strip
    here — rather than simulator-local — makes the accepted command set
    impossible to drift again.
    """
    command = command.lstrip("/")
    return COMMAND_ALIASES.get(command, command)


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
RESERVED_ACTION_KEYS = frozenset({"agent_id", "_tab_label", "_app_config"})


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


# Bounds for the `config max_past_actions` command. The context is rebuilt every
# turn, so an unbounded history window inflates every prompt. Both the simulator
# (the contract) and the production runner enforce these from this single
# definition so the accepted range cannot drift (issue #058).
MIN_PAST_ACTIONS = 3
MAX_PAST_ACTIONS_CAP = 200

# Stored alarm-message cap for the `set_alarm` command. The production runner
# and the simulator both clamp to this single definition (issue #102) so a long
# model echo cannot bloat the alarm row on one path but not on the other.
MAX_ALARM_MESSAGE_CHARS = 500


def normalize_alarm_message(value) -> str:
    """Coerce the optional ``set_alarm`` ``message`` to the string SQLite stores.

    The production runner used ``str(value or "")`` inline while the simulator
    passed the raw JSON value into ``AlarmService.set_alarm``; a dict/list
    message reached ``sqlite3`` as an unsupported bind parameter and aborted the
    whole rehearsal session (issue #148). Falsy non-strings (``0``, ``False``,
    ``[]``) also diverged. Both dispatch paths now funnel through this single
    definition so the accepted message input cannot drift again. The #102
    length clamp stays in each caller, separate and unchanged.
    """
    return str(value or "")


# Shared error payloads for past-time commands. The production runner records
# these verbatim into __past_actions__ and the simulator both returns them and
# records them; defining them here keeps the wording/state from re-diverging
# after the original drift was fixed (issue #128).
PAST_ALARM_ERROR = "Alarm time is in the past"
PAST_WAIT_UNTIL_ERROR = "Target time is in the past"

# Default interaction budget applied when a note command omits
# ``max_interactions``. Both the production runner and the simulator reference
# this single value for ``reset_note_lifetime``, so a missing parameter cannot
# make one path reset to 10 while the other silently ignores the command
# (issue #112). ``NotesManager.create_note`` keeps its own 10 default (there is
# no behavioral drift there — see #112).
DEFAULT_MAX_INTERACTIONS = 10


def past_actions_error(value: int) -> Optional[str]:
    """Shared out-of-range error for a `config max_past_actions` value.

    ``value`` is the already int-coerced number, so both paths report the same
    message for the same input (including the legacy ``-1`` used for a
    non-numeric value). Returns ``None`` when the value is in range.
    """
    if value < MIN_PAST_ACTIONS:
        return f"max_past_actions must be at least {MIN_PAST_ACTIONS}, got {value}"
    if value > MAX_PAST_ACTIONS_CAP:
        return f"max_past_actions must be at most {MAX_PAST_ACTIONS_CAP}, got {value}"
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
    return max(MIN_PAST_ACTIONS, min(number, MAX_PAST_ACTIONS_CAP))
