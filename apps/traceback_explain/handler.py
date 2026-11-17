"""Read-only traceback parser: exception + ordered frames + a focused file:line.

No subprocess, no writes, no execution. Frame source lines are read only through
the path guard. Only core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import os
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "traceback_explain"
_MAX_FRAMES = 30
_MAX_SOURCE_LINES = 10
_MAX_TEXT_CHARS = 8_000
_MAX_FRAME_FILE_BYTES = 1024 * 1024
_MAX_PATH_CHARS = 400
_MAX_FUNC_CHARS = 200
_MAX_MSG_CHARS = 500
_INTERFACE_MAX_LINES = 30
_INTERFACE_MAX_CHARS = 4_000

_RE_FRAME = re.compile(r'^\s*File\s+"([^"]+)",\s+line\s+(\d+),\s+in\s+(.+?)\s*$')
_EXC_SUFFIXES = ("Error", "Exception", "Warning", "Interrupt", "Exit", "Failure")
_RE_EXC = re.compile(
    r'^\s*(?:E\s{3})?([A-Za-z_][A-Za-z0-9_.]*(?:' + "|".join(_EXC_SUFFIXES) + r'))\s*:\s*(.*)$'
)
_RE_EXC_BARE = re.compile(
    r'^\s*(?:E\s{3})?([A-Za-z_][A-Za-z0-9_.]*(?:' + "|".join(_EXC_SUFFIXES) + r'))\s*$'
)


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _coerce_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
    return default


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


def _fail(error: str) -> dict:
    return {
        "success": False,
        "error": error,
        "exception_type": "",
        "exception_message": "",
        "frames": [],
        "frame_count": 0,
        "focus": {},
        "read_params": {},
        "truncated": False,
        "past_action_summary": f"traceback_explain failed: {error}",
    }


def _read_source(params: dict, cfg: dict, max_chars: int) -> tuple[str, bool]:
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=max_chars)
        return capped, trunc

    raw_path = params.get("path", "")
    if raw_path and str(raw_path).strip():
        resolved = resolve_fs_path(raw_path, app_config=cfg, expect="file", must_exist=True)
        with open(resolved, "rb") as fh:
            data = fh.read(max_chars * 2 + 1)
        file_trunc = len(data) > max_chars * 2
        if b"\0" in data[:8192]:
            raise ValueError("log file appears to be binary (NUL byte found)")
        text = data.decode("utf-8", errors="replace")
        capped, trunc, _ = truncate_text(text, max_chars=max_chars)
        return capped, trunc or file_trunc

    raise ValueError("no input: pass text or a path-guarded log file")


def _frame_source(frame: dict, working_dir: str, cfg: dict, max_source_lines: int) -> bool:
    """Populate frame['source']/['resolved']/['skipped']; return True if capping occurred."""
    raw = frame["file"]
    candidate = raw if os.path.isabs(raw) else os.path.join(working_dir or ".", raw)
    try:
        resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
        with open(resolved, "rb") as fh:
            data = fh.read(_MAX_FRAME_FILE_BYTES + 1)
        if b"\0" in data[:8192]:
            raise ValueError("binary file")
        lines = data.decode("utf-8", errors="replace").splitlines()
        ln = frame["line"]
        half = max_source_lines // 2
        lo = max(0, ln - 1 - half)
        hi = min(len(lines), ln + half)
        snippet_lines = [f"{i + 1}: {lines[i]}" for i in range(lo, hi)]
        if not snippet_lines:
            raise ValueError("line out of range")
        char_budget = max(200, max_source_lines * 200)
        snippet, trunc, _ = truncate_text("\n".join(snippet_lines), max_chars=char_budget)
        frame["source"] = snippet
        frame["resolved"] = resolved
        frame["skipped"] = ""
        return trunc
    except Exception as e:
        frame["source"] = ""
        frame["skipped"] = f"path not readable: {type(e).__name__}"
        return False


def parse_traceback(
    text: str,
    working_dir: str,
    cfg: dict,
    max_frames: int,
    max_source_lines: int,
    include_source: bool,
    focus_index: Optional[int],
) -> dict:
    lines = text.splitlines()
    frames: list[dict] = []
    exc_type = exc_msg = ""

    for ln in lines:
        m = _RE_FRAME.match(ln)
        if m:
            path, _, func = m.group(1).strip(), m.group(2), m.group(3).strip()
            path, _, _ = truncate_text(path, max_chars=_MAX_PATH_CHARS, marker="")
            func, _, _ = truncate_text(func, max_chars=_MAX_FUNC_CHARS, marker="")
            frames.append({
                "file": path,
                "line": int(m.group(2)),
                "func": func,
                "source": "",
                "skipped": "",
            })
            continue
        m = _RE_EXC.match(ln) or _RE_EXC_BARE.match(ln)
        if m:
            exc_type = m.group(1)
            msg, _, _ = truncate_text(m.group(2), max_chars=_MAX_MSG_CHARS, marker="")
            exc_msg = msg

    if not frames and not exc_type:
        return _fail("no traceback found in input")

    truncated = False
    if len(frames) > max_frames:
        frames = frames[:max_frames]
        truncated = True

    if include_source:
        for frame in frames:
            if _frame_source(frame, working_dir, cfg, max_source_lines):
                truncated = True

    if focus_index is not None:
        if focus_index < 1 or focus_index > len(frames):
            return _fail(f"focus_index out of range (1-{len(frames)})")
        focus_frame = frames[focus_index - 1]
    else:
        resolvable = [f for f in frames if f.get("source")]
        focus_frame = resolvable[-1] if resolvable else (frames[-1] if frames else None)

    focus: dict = {}
    read_params: dict = {}
    if focus_frame is not None:
        fp = focus_frame.get("resolved") or focus_frame["file"]
        focus = {
            "file": fp,
            "line": focus_frame["line"],
            "func": focus_frame["func"],
            "source": focus_frame.get("source", ""),
        }
        read_params = {"path": fp, "filePath": fp, "line": focus_frame["line"]}

    floc = f"{focus.get('file', '')}:{focus.get('line', '')}" if focus else "none"
    summary = f"traceback_explain: {exc_type or '?'} -> frames={len(frames)} focus={floc}"
    return {
        "success": True,
        "exception_type": exc_type,
        "exception_message": exc_msg,
        "frames": frames,
        "frame_count": len(frames),
        "focus": focus,
        "read_params": read_params,
        "truncated": truncated,
        "past_action_summary": summary + (" (truncated)" if truncated else ""),
    }


def execute_traceback_explain(
    text: str = "",
    path: str = "",
    working_dir: str = "",
    focus_index: Optional[int] = None,
    include_source: bool = True,
    max_frames: int = 12,
    max_source_lines: int = 3,
    app_config: Optional[dict] = None,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    frame_cap = _coerce_int(
        max_frames if max_frames is not None else cfg.get("max_frames", 12),
        12, 1, _MAX_FRAMES,
    )
    source_cap = _coerce_int(
        max_source_lines if max_source_lines is not None else cfg.get("max_source_lines", 3),
        3, 1, _MAX_SOURCE_LINES,
    )
    char_cap = _coerce_int(cfg.get("max_text_chars", 4000), 4000, 1, _MAX_TEXT_CHARS)
    include_source = _coerce_bool(include_source, True)
    wd = str(working_dir or cfg.get("working_dir", ".") or ".").strip() or "."

    try:
        source, text_trunc = _read_source({"text": text, "path": path}, cfg, char_cap)
    except Exception as e:
        return path_error_result(e, path) if path else _fail(str(e))

    result = parse_traceback(
        source, wd, cfg, frame_cap, source_cap, include_source, focus_index,
    )
    if result.get("success") and text_trunc:
        result["truncated"] = True
        result["past_action_summary"] += " (truncated)"
    return result


def generate_traceback_explain_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("path") or (result or {}).get("path"):
        request_lines.append(f"  Path: {params.get('path') or (result or {}).get('path')}")
    elif params.get("text"):
        request_lines.append(f"  Input: text ({len(str(params['text']))} chars)")

    def success_lines(res: dict):
        etype = res.get("exception_type", "")
        lines = [f"  {etype}: {res.get('exception_message', '')}" if etype else "  (no exception line)"]
        focus = res.get("focus") or {}
        floc = (
            f"{focus.get('file', '')}:{focus.get('line', '')} in {focus.get('func', '')}"
            if focus else "none"
        )
        lines.append(f"  Frames: {res.get('frame_count', 0)} (focus: {floc})")
        if res.get("truncated"):
            lines.append("  (capped: frames/source)")
        rows = []
        for i, f in enumerate(res.get("frames", []), 1):
            src = str(f.get("source", "")).replace("\n", " | ")
            if f.get("skipped"):
                src = f"[{f['skipped']}]"
            rows.append(f"{i}. {f.get('file', '')}:{f.get('line', '')} in {f.get('func', '')} — {src}")
        lines.append("")
        if not rows:
            lines.append("  (no frames)")
            return lines
        preview, pre_trunc, _, _ = truncate_lines(
            "\n".join(rows), max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
        )
        lines.extend("  " + line for line in preview.splitlines())
        if pre_trunc:
            lines.append("  ... (rows truncated)")
        return lines

    return build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"text": "<traceback>"} or {"path": "logs/fail.log"}.',
    )


class TracebackExplainHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_traceback_explain_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_traceback_explain(
            text=params.get("text", ""),
            path=params.get("path", ""),
            working_dir=params.get("working_dir", ""),
            focus_index=params.get("focus_index"),
            include_source=params.get("include_source", True),
            max_frames=params.get("max_frames", 12),
            max_source_lines=params.get("max_source_lines", 3),
            app_config=cfg,
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["path"] = params.get("path", "")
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
            return f"traceback_explain failed: {result.get('error', 'unknown error')}"
        return (
            f"traceback_explain: {result.get('exception_type', '?')} -> "
            f"frames={result.get('frame_count', 0)}"
        )
