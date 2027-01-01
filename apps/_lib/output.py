from __future__ import annotations

import json
from typing import Any


def truncate_text(text: str | None, max_chars: int = 64000, marker: str = "\n... [truncated]") -> tuple[str, bool, int]:
    if text is None:
        return "", False, 0
    if not isinstance(text, str):
        text = str(text)
    total = len(text)
    if total <= max_chars:
        return text, False, total
    # Issue #254: reserve room for the marker *and* the appended suffix so the
    # returned string honors max_chars. The suffix length depends on keep, so
    # iterate to a fixed point (lengths stabilize within a digit boundary).
    keep = max(0, max_chars - len(marker))
    for _ in range(3):
        suffix = f" ({total - keep} more chars)"
        keep = max(0, max_chars - len(marker) - len(suffix))
    suffix = f" ({total - keep} more chars)"
    out = text[:keep] + marker + suffix
    if len(out) > max_chars:
        out = out[:max_chars]
    return out, True, total


def truncate_lines(text: str | None, max_lines: int = 200, max_chars: int = 8000) -> tuple[str, bool, int, int]:
    if text is None:
        return "", False, 0, 0
    if not isinstance(text, str):
        text = str(text)
    lines = text.splitlines()
    total_lines = len(lines)
    truncated = False
    if total_lines > max_lines:
        lines = lines[:max_lines]
        truncated = True
    out = "\n".join(lines)
    total_chars = len(text)
    if len(out) > max_chars:
        out, t2, _ = truncate_text(out, max_chars=max_chars)
        truncated = truncated or t2
    if truncated:
        out += f"\n... [truncated output: {total_lines} lines, {total_chars} chars total]"
    return out, truncated, total_lines, total_chars


def compact_for_past_action(result: dict, max_chars: int = 8000) -> dict:
    """Return a compact, JSON-safe copy of an execute/open/close result for past-actions storage."""
    if not isinstance(result, dict):
        try:
            s = json.dumps(result, ensure_ascii=False)
        except Exception:
            s = str(result)
        s, _, _ = truncate_text(s, max_chars=max_chars)
        return {"value": s}

    compact: dict[str, Any] = {}
    # Preserve key outcome fields
    for k in ("success", "status", "error", "tab_id", "app_id", "path", "file_path",
              "exit_code", "match_count", "returned_count", "truncated", "size", "line_count",
              "past_action_summary", "_dropped_tab_updates"):
        if k in result and result[k] is not None:
            v = result[k]
            if isinstance(v, str):
                v, _, _ = truncate_text(v, max_chars=1000)
            compact[k] = v

    # Include a short summary/content preview if useful and small
    summary = result.get("past_action_summary")
    if summary and "past_action_summary" not in compact:
        s, _, _ = truncate_text(str(summary), max_chars=1000)
        compact["past_action_summary"] = s

    # Do NOT include bulky/internal fields
    # (_update_tabs, _open_tabs, _wait_seconds, stdout/stderr/content/matches/snapshot/etc.)
    # If nothing informative captured, add minimal marker
    if not compact:
        compact["success"] = result.get("success")
    return compact


def preview_lines(rows: list[str], *, max_lines: int = 50, max_chars: int = 8000,
                  indent: str = "  ", marker: str | None = "  ... (truncated)",
                  blank: bool = True, force_marker: bool = False) -> list[str]:
    """Render capped row previews: blank line, indented rows, optional marker.

    Wraps :func:`truncate_lines`; callers pass their own caps/marker so output
    stays byte-identical after migration. Returns a list of lines (no trailing newline).
    ``marker=None`` disables the marker; ``force_marker`` appends it even when
    the preview itself was not truncated (for callers OR-ing stored flags).
    """
    out_lines: list[str] = []
    if blank:
        out_lines.append("")
    preview, was_truncated, _, _ = truncate_lines(
        "\n".join(rows), max_lines=max_lines, max_chars=max_chars,
    )
    out_lines.extend(f"{indent}{line}" for line in preview.splitlines())
    if marker and (was_truncated or force_marker):
        if not out_lines or out_lines[-1] != marker:
            out_lines.append(marker)
    return out_lines


def finalize_interface(out: str, was_truncated: bool,
                       marker: str = "\n  ... (interface truncated to keep the tab compact)") -> str:
    """Append the interface-tail truncation marker (idempotent)."""
    if was_truncated and "[truncated" not in out and marker not in out:
        out += marker
    return out


def mark_truncated(summary: str, truncated: bool, *,
                   suffix: str = " (truncated)") -> str:
    """Annotate a ``past_action_summary`` with the canonical truncation suffix."""
    if not truncated:
        return summary
    if summary.endswith(suffix):
        return summary
    return summary + suffix


def capped_json_hint(obj: object, max_chars: int = 200,
                     marker: str = "...") -> str:
    """Serialize ``obj`` to compact JSON that always parses (issue #512).

    Unlike slicing the serialized string (which breaks mid-object and emits
    invalid JSON into ``Next:``/``Focus:`` tab lines), this shortens string
    *values* before serialization and drops tail items/keys only when no
    string leaf remains. The return value always round-trips ``json.loads``.
    """
    import copy as _copy

    def _dump(o: object) -> str:
        try:
            return json.dumps(o, ensure_ascii=False, separators=(",", ":"),
                              default=str)
        except (TypeError, ValueError):
            return '"<unserializable>"'

    raw = _dump(obj)
    if len(raw) <= max_chars:
        return raw
    work = _copy.deepcopy(obj) if isinstance(obj, (dict, list)) else obj
    for _ in range(24):
        raw = _dump(work)
        if len(raw) <= max_chars:
            return raw
        best = None
        stack = [work]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                for k, v in node.items():
                    if isinstance(v, str):
                        if best is None or len(v) > len(best[2]):
                            best = (node, k, v)
                    elif isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    if isinstance(v, str):
                        if best is None or len(v) > len(best[2]):
                            best = (node, i, v)
                    elif isinstance(v, (dict, list)):
                        stack.append(v)
        if best is None:
            if isinstance(work, list) and work:
                work.pop()
            elif isinstance(work, dict) and work:
                work.pop(next(reversed(work)))
            else:
                break
        else:
            parent, key, sval = best
            over = len(raw) - max_chars
            keep = max(0, len(sval) - over - len(marker))
            parent[key] = sval[:keep] + (marker if keep < len(sval) else "")
    raw = _dump(work)
    return raw if len(raw) <= max_chars else "{}"


def cap_lines(lines: list, limit: int = 50,
              marker: str = "... ({n} more lines truncated)") -> list:
    """Cap a rendered line list, preserving the human-visible marker (issue #564).

    ``marker`` is formatted with ``n`` = number of hidden lines. The default
    matches the ``more lines truncated`` marker shared by cron_job,
    memory_search, notify and reminder; pass e.g.
    ``"... ({n} more lines omitted)"`` for the #105 family without changing
    their visible text.
    """
    if len(lines) > limit:
        hidden = len(lines) - limit + 1
        return list(lines[:limit - 1]) + ["  " + marker.format(n=hidden)]
    return lines
