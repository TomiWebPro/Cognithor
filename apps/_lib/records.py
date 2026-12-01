"""Shared record helpers for app handlers: field access, column union, normalization."""
from __future__ import annotations

import json
from typing import Any, Optional


def row_get(row: Any, key: str, default: Any = None) -> Any:
    """Read one named field from a heterogeneous row (dict / sqlite Row / object)."""
    try:
        return row[key]
    except (TypeError, KeyError, IndexError):
        try:
            return row.get(key, default)
        except AttributeError:
            return default


def columns_of(rows: list) -> list[str]:
    """Ordered union of keys across row dicts (first-seen order, no dupes)."""
    cols: list[str] = []
    for row in rows or []:
        if isinstance(row, dict):
            for k in row.keys():
                if k not in cols:
                    cols.append(k)
    return cols


def normalize_records(raw: Any, label: str, *, max_rows: int,
                      field_caps: Optional[dict[str, int]] = None,
                      id_field: Optional[str] = None,
                      dedupe: bool = True) -> tuple[Optional[list], str, bool]:
    """Decode -> list check -> row cap -> per-item dict guard -> field caps -> dedupe.

    Returns ``(rows | None, error, truncated)``. ``rows`` is ``None`` only when
    the input itself is invalid; over-cap input returns an error (no silent drop).
    """
    field_caps = field_caps or {}
    if raw is None or raw == "":
        return [], "", False
    data = raw
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except (ValueError, TypeError):
            return None, f"{label} must be a valid JSON array", False
    if not isinstance(data, list):
        return None, f"{label} must be a valid JSON array", False
    if len(data) > max_rows:
        return None, f"{label} has {len(data)} rows (max {max_rows})", False
    out: list[dict] = []
    truncated = False
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        for field, cap in field_caps.items():
            if field in row and isinstance(row[field], str) and len(row[field]) > cap:
                row[field] = row[field][:cap]
                truncated = True
        if dedupe and id_field:
            ident = str(row.get(id_field) or "")
            key = " ".join(ident.casefold().split())
            if key and key in seen:
                continue
            if key:
                seen.add(key)
        out.append(row)
    return out, "", truncated
