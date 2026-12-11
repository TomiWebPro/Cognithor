from __future__ import annotations
"""workflow shared core: constants, coercions, token syntax (split from handler.py, issue #349)."""
import json
import re
from apps._lib.output import truncate_text

__all__ = [
    "_APP_ID_RE",
    "_CONTROL_RE",
    "_DEFAULT_MAX_CHARS",
    "_DEFAULT_MAX_STEPS",
    "_DEFAULT_MODE",
    "_DEFAULT_TIMEOUT",
    "_HARD_MAX_CHARS",
    "_HARD_MAX_STEPS",
    "_HARD_TIMEOUT",
    "_INTERFACE_LINES",
    "_LABEL_RE",
    "_MAX_BOUND_CHARS",
    "_MAX_ERROR_CHARS",
    "_MAX_HINTS",
    "_MAX_HINT_ACTION_CHARS",
    "_MAX_PARAM_CHARS",
    "_MAX_STEPS_JSON_CHARS",
    "_MODES",
    "_RESULT_SUMMARY_CHARS",
    "_STEP_STR_CHARS",
    "_TOKEN_RE",
    "_TOKEN_START_RE",
    "_TokenError",
    "_bool_value",
    "_clamp_int",
    "_clean_str",
    "_config_app_list",
    "_mode_value",
]

_DEFAULT_MAX_STEPS = 8
_HARD_MAX_STEPS = 8
_DEFAULT_MAX_CHARS = 6000
_HARD_MAX_CHARS = 12000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 60
_STEP_STR_CHARS = 200
_INTERFACE_LINES = 48

# Issue #344: explicit bounded executor. ``mode="stage"`` (default) keeps the
# original fan-out behaviour; ``mode="run"`` executes the declared step list in
# order through the already-registered handlers and binds earlier results into
# later params with ``{{label.field}}`` / ``{{step_index.field}}`` tokens.
_DEFAULT_MODE = "stage"
_MODES = ("stage", "run")
_RESULT_SUMMARY_CHARS = 500
_MAX_BOUND_CHARS = 4000
_MAX_PARAM_CHARS = 4000
_MAX_STEPS_JSON_CHARS = 60000
_MAX_HINT_ACTION_CHARS = 900
_MAX_HINTS = 3
_MAX_ERROR_CHARS = 300
_LABEL_RE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
_TOKEN_RE = re.compile(r"\{\{\s*([A-Za-z0-9_][A-Za-z0-9_.\-]{0,127})\s*\}\}")
_TOKEN_START_RE = re.compile(r"\{\{")


class _TokenError(ValueError):
    """A ``{{...}}`` binding token that cannot be resolved before execution."""


# Issue #212: no static per-app allowlist. Any well-formed app id may be a
# stage — core's process_tab_operations is the single choke point that enforces
# install/enable policy (it catches ValueError and skips unauthorized tabs).
# Injected workflow config may optionally narrow the set via ``allowed_apps``
# or ``denied_apps``; rejected stages are surfaced explicitly instead of being
# silently dropped.
_APP_ID_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = _STEP_STR_CHARS) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _config_app_list(cfg: dict, key: str) -> set[str]:
    """Read an optional list/set of app ids from the injected workflow config."""
    raw = cfg.get(key)
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raw = [raw]
    if not isinstance(raw, (list, tuple, set)):
        return set()
    return {str(x).strip() for x in raw if str(x).strip()}


def _mode_value(value) -> str:
    mode = str(value or _DEFAULT_MODE).strip().lower()
    return mode if mode in _MODES else _DEFAULT_MODE


def _bool_value(value, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return default
