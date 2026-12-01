"""Shared param-coercion helpers for app handlers.

Single-value coercers (``as_dict``/``as_list`` without error strings) live
elsewhere; this module owns the ``(value, error)`` tuple contracts plus the
delimiter-splitting string-list coercer.
"""
from __future__ import annotations

import json
from typing import Any, Optional


def as_list_result(raw: Any, label: str = "value") -> tuple[Optional[list], str]:
    """Coerce ``raw`` (native list or JSON string) to ``(list | None, error)``.

    Policy: absent/empty -> ``([], "")``; malformed JSON or non-list ->
    ``(None, f"{label} must be a valid JSON array")``.
    """
    if raw is None or raw == "":
        return [], ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return None, f"{label} must be a valid JSON array"
    if isinstance(data, list):
        return list(data), ""
    return None, f"{label} must be a valid JSON array"


def as_obj_result(raw: Any, label: str = "value") -> tuple[dict, str]:
    """Coerce ``raw`` (native dict or JSON string) to ``(dict, error)``.

    Policy: absent/empty -> ``({}, "")``; malformed JSON ->
    ``({}, f"{label} must be a valid JSON object")``; non-dict ->
    ``({}, f"{label} must be a JSON object")``.
    """
    if raw is None or raw == "":
        return {}, ""
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return {}, f"{label} must be a valid JSON object"
    if isinstance(data, dict):
        return dict(data), ""
    return {}, f"{label} must be a JSON object"


def str_list(value: Any, *, clean=None) -> list[str]:
    """Coerce a param into a case-preserving, deduped list of stripped strings.

    Canonical ``_str_list`` body: list/tuple/set items, comma/newline-split
    strings, or a single scalar; dicts are NOT handled (callers unwrap keys
    first). ``clean`` is an optional per-item transform returning ``None``
    to drop the item.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    elif isinstance(value, str):
        raw = value.replace("\n", ",").split(",")
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if clean is not None:
            s = clean(s)
            if s is None:
                continue
            s = str(s)
        if s and s not in out:
            out.append(s)
    return out
