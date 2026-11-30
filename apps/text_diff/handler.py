from __future__ import annotations

import difflib
import os
from pathlib import Path
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import PathAccessError, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "text_diff"
_MAX_INPUT_CHARS = 200_000
_READ_CHUNK_CHARS = 64 * 1024  # issue #224: bounded read window
_MAX_CONTEXT_LINES = 20
_MAX_DIFF_LINES = 400
_RESULT_MAX_CHARS = 12_000
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 4_000

# Issue #469: local stand-in for the gate-owned apps/_lib/path_guard.py
# service-path deny-list (#182). Diffing must not become an alternate reader
# for the JWT signing-key store, even when fs_allow_roots includes it.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DENIED_DIRS = ("data", ".git")
_DENIED_FILE_NAMES = frozenset({
    "endpoint_config.json", "cognithor.db", "cognithor_logs.db",
    ".env", ".git-credentials", ".netrc", "id_rsa", "id_ed25519",
})
_DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")


def _service_path_error(resolved: str) -> Optional[str]:
    """Return an observable policy error for service-owned paths (issue #182)."""
    try:
        real = os.path.realpath(resolved)
        path = Path(real)
        denied = False
        for name in _DENIED_DIRS:
            denied_dir = (_PROJECT_ROOT / name).resolve()
            if path == denied_dir or denied_dir in path.parents:
                denied = True
                break
        lc_name = path.name.lower()
        if lc_name in _DENIED_FILE_NAMES or lc_name.endswith(_DENIED_SUFFIXES):
            denied = True
        if not denied:
            return None
    except Exception:
        return None
    return "Service configuration paths are not accessible to apps (issue #182)"


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _label(value, default: str) -> str:
    text = str(value).strip() if value is not None else ""
    return text[:120] if text else default


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _fail(error: str, a_label="before", b_label="after") -> dict:
    return {
        "success": False,
        "changed": False,
        "diff": "",
        "lines_added": 0,
        "lines_removed": 0,
        "hunk_count": 0,
        "truncated": False,
        "a_label": a_label,
        "b_label": b_label,
        "error": error,
        "past_action_summary": f"text_diff failed: {error}",
    }


def _read_side(inline, path, app_config: dict, side: str):
    """Resolve one diff side. Returns (text, source, input_truncated)."""
    raw_path = "" if path is None else str(path).strip()
    if raw_path:
        base = str(app_config.get("working_dir") or ".").strip() or "."
        candidate = raw_path if os.path.isabs(raw_path) else os.path.join(base, raw_path)
        resolved = resolve_fs_path(candidate, app_config=app_config, default=base, expect="file")
        # Issue #469: deny service-owned files before any byte is read, so the
        # live JWT signing key cannot be shifted into the result window.
        service_error = _service_path_error(resolved)
        if service_error:
            raise PathAccessError(service_error)
        # Issue #224: stream only the cap + 1 chars. The declared 200k cap used
        # to be applied *after* fh.read(), so a huge file was fully decoded and
        # allocated before being thrown away. Peak memory is now O(cap+chunk)
        # and `truncate_text` still reports "input truncated" truthfully.
        parts: list[str] = []
        remaining = _MAX_INPUT_CHARS + 1
        with open(resolved, "r", encoding="utf-8", errors="replace") as fh:
            while remaining > 0:
                chunk = fh.read(min(_READ_CHUNK_CHARS, remaining))
                if not chunk:
                    break
                parts.append(chunk)
                remaining -= len(chunk)
        data = "".join(parts)
        source = f"file:{resolved}"
    else:
        data = "" if inline is None else (inline if isinstance(inline, str) else str(inline))
        source = "inline"

    capped, was_truncated, _ = truncate_text(data, max_chars=_MAX_INPUT_CHARS, marker="\n... [input truncated]")
    if was_truncated:
        source += " (input truncated)"
    return capped, source, was_truncated


def execute_text_diff(
    a=None,
    b=None,
    a_path=None,
    b_path=None,
    a_label="before",
    b_label="after",
    context_lines=3,
    max_lines=120,
    app_config=None,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    al = _label(a_label, "before")
    bl = _label(b_label, "after")

    # A side is resolvable if inline text was supplied (even "" is a valid
    # empty side) or a file path was given. Only fully absent sides fail.
    has_ap = bool(str(a_path).strip()) if a_path is not None else False
    has_bp = bool(str(b_path).strip()) if b_path is not None else False
    has_a = (a is not None) or has_ap
    has_b = (b is not None) or has_bp
    if not has_a or not has_b:
        return _fail(
            "Both sides are required: provide inline a/b text or a_path/b_path file paths.",
            al,
            bl,
        )

    try:
        a_text, a_source, a_trunc = _read_side(a, a_path, cfg, "before")
        b_text, b_source, b_trunc = _read_side(b, b_path, cfg, "after")
    except Exception as e:
        return path_error_result(e, a_path if has_ap else b_path)

    n = _coerce_int(context_lines, 3, 0, _MAX_CONTEXT_LINES)
    cap = _coerce_int(max_lines, 120, 1, _MAX_DIFF_LINES)

    changed = a_text != b_text
    rows = list(difflib.unified_diff(
        a_text.splitlines(),
        b_text.splitlines(),
        fromfile=al,
        tofile=bl,
        n=n,
        lineterm="",
    ))
    added = sum(1 for r in rows if r.startswith("+") and not r.startswith("+++"))
    removed = sum(1 for r in rows if r.startswith("-") and not r.startswith("---"))
    hunks = sum(1 for r in rows if r.startswith("@@"))
    raw_diff = "\n".join(rows) if changed else ""

    shown, out_trunc, total_lines, total_chars = truncate_lines(
        raw_diff, max_lines=cap, max_chars=_RESULT_MAX_CHARS
    )
    truncated = bool(a_trunc or b_trunc or out_trunc)

    result = {
        "success": True,
        "changed": changed,
        "diff": shown,
        "lines_added": added,
        "lines_removed": removed,
        "hunk_count": hunks,
        "truncated": truncated,
        "a_label": al,
        "b_label": bl,
        "a_source": a_source,
        "b_source": b_source,
        "diff_lines": total_lines,
        "diff_chars": total_chars,
    }
    result["past_action_summary"] = (
        f"text_diff: +{added}/-{removed} ({'changed' if changed else 'unchanged'})"
        + (" (truncated)" if truncated else "")
    )
    return result


def generate_text_diff_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    al = params.get("a_label") or (result or {}).get("a_label") or ""
    bl = params.get("b_label") or (result or {}).get("b_label") or ""

    request_lines: list[str] = []
    if al or bl:
        request_lines.append(f"  {al or 'before'} -> {bl or 'after'}")
    for key in ("a_path", "b_path"):
        if params.get(key):
            request_lines.append(f"  {key}: {params[key]}")

    def success_lines(res: dict):
        lines = [
            f"  {res.get('a_label', 'before')} -> {res.get('b_label', 'after')}",
            f"  Changed: {res.get('changed')}  (+{res.get('lines_added', 0)}/-{res.get('lines_removed', 0)}, "
            f"{res.get('hunk_count', 0)} hunk(s))",
        ]
        if res.get("truncated"):
            lines.append("  (input/output truncated)")
        diff = res.get("diff") or ""
        shown, out_trunc, total_lines, total_chars = truncate_lines(
            diff, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS
        )
        lines.append("")
        if shown.strip():
            lines.extend("  " + line for line in shown.splitlines())
        else:
            lines.append("  (no changes)")
        if out_trunc:
            lines.append(f"  ... (diff truncated: {total_lines} lines, {total_chars} chars)")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"a": "...", "b": "..."}.',
    )


class TextDiffHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_text_diff_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        app_config = _app_config_from(params, self)
        result = execute_text_diff(
            a=params.get("a"),
            b=params.get("b"),
            a_path=params.get("a_path"),
            b_path=params.get("b_path"),
            a_label=params.get("a_label", "before"),
            b_label=params.get("b_label", "after"),
            context_lines=params.get("context_lines", 3),
            max_lines=params.get("max_lines", 120),
            app_config=app_config,
        )

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["a_label"] = result.get("a_label", params.get("a_label", "before"))
            stored["b_label"] = result.get("b_label", params.get("b_label", "after"))
            result["_update_tabs"] = [
                {
                    "app_id": _APP_ID,
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"text_diff failed: {result.get('error', 'unknown error')}"
        return (
            f"text_diff: +{result.get('lines_added', 0)}/-{result.get('lines_removed', 0)} "
            f"({'changed' if result.get('changed') else 'unchanged'})"
        )
