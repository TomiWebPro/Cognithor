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


def project_state_for_tab(state: Any, *, max_rows_per_set: int = 20,
                           max_chars: int = 8192) -> dict:
    """Bounded render-relevant projection of a name->rows registry (#302).

    Per set keep the name, the total row count and the first already-capped
    rows plus a truncation marker; then shrink row lists until the serialized
    form fits ``max_chars``. Tab params persist this (~KB), never the
    multi-MB working dataset; the full registry lives in the app-owned
    record store and is rehydrated on execute.
    """
    if not isinstance(state, dict):
        return {}
    proj: dict[str, dict] = {}
    for name, rows in state.items():
        rows = rows if isinstance(rows, list) else []
        kept = [r for r in rows[:max_rows_per_set] if isinstance(r, dict)]
        proj[str(name)] = {
            "name": str(name),
            "row_count": len(rows),
            "rows": kept,
            "truncated": len(rows) > len(kept),
        }
    for _ in range(64):
        try:
            raw = json.dumps(proj, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            break
        if len(raw) <= max_chars:
            break
        biggest = max(proj.values(), key=lambda v: len(v["rows"]),
                      default=None)
        if not biggest or not biggest["rows"]:
            break
        biggest["rows"].pop()
        biggest["truncated"] = True
    return proj


def expand_state_projection(proj: Any) -> dict:
    """Expand a tab-persisted projection back to name->rows (lossy, #302).

    Passes legacy full-shape registries ``{name: [rows]}`` through
    unchanged; projection entries ``{name: {"rows": [...]}}`` expand to
    their bounded row lists. Follow-up executes prefer the full registry
    from the app-owned record store; this is only the bounded fallback.
    """
    if not isinstance(proj, dict):
        return {}
    out: dict[str, list] = {}
    for name, val in proj.items():
        if isinstance(val, list):
            out[str(name)] = [r for r in val if isinstance(r, dict)]
        elif isinstance(val, dict) and isinstance(val.get("rows"), list):
            out[str(name)] = [r for r in val["rows"] if isinstance(r, dict)]
    return out


def get_dotted(obj: Any, path: str, *, max_depth: int = 12,
               allow_index: bool = True,
               allow_negative: bool = False) -> tuple[bool, Any]:
    """Resolve a dotted path against nested dicts/lists (issue #448).

    One documented contract replacing three divergent locals: returns
    ``(found, value)``. Empty segments are skipped; dict keys win over
    indices. List indices must be all digits (``allow_negative`` additionally
    permits ``-N`` Python-style indexing with bounds checks). At most
    ``max_depth`` segments are traversed — deeper paths report not-found.
    """
    if not isinstance(path, str) or not path.strip():
        return False, None
    cur = obj
    depth = 0
    for part in path.strip().split("."):
        if not part:
            continue
        depth += 1
        if depth > max_depth:
            return False, None
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif allow_index and isinstance(cur, list):
            if part.isdigit():
                idx = int(part)
            elif allow_negative and part.startswith("-") and part[1:].isdigit():
                idx = int(part)
            else:
                return False, None
            if idx < -len(cur) or idx >= len(cur):
                return False, None
            cur = cur[idx]
        else:
            return False, None
    return True, cur
