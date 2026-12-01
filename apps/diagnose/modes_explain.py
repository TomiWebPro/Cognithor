from __future__ import annotations
"""diagnose modes_explain: _mode_explain (split from handler.py, issue #349)."""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text, mark_truncated
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

from apps.diagnose._shared import *  # noqa: F401,F403

def _mode_explain(text, wd, cfg, rows, max_lines, focus_index, include_source):
    frames, exc_type, exc_msg = [], "", ""
    for ln in text.splitlines():
        m = R["frame"].match(ln)
        if m:
            frames.append({"file": _cap(m.group(1).strip(), 400), "line": int(m.group(2)),
                           "func": _cap(m.group(3).strip(), 200), "source": "", "skipped": ""})
            continue
        m = R["exc"].match(ln) or R["exc_bare"].match(ln)
        if m:
            exc_type = m.group(1)
            exc_msg = truncate_text(m.group(2), max_chars=500, marker="")[0]
    if not frames and not exc_type:
        return _fail("explain", "no traceback found in input")
    truncated = len(frames) > rows
    frames = frames[:rows]
    if include_source:
        # Issue #244: one cumulative byte budget for the whole frame loop so
        # up to 100 frames cannot multiply the bounded read back up to ~100x.
        remaining = _EXPLAIN_TOTAL_SOURCE_BUDGET
        for fr in frames:
            was_tr, spent = _frame_source(fr, wd, cfg, max_lines, budget=remaining)
            remaining = max(0, remaining - spent)
            if was_tr:
                truncated = True
    if focus_index is not None:
        fi = _int(focus_index, 1, 1, max(1, len(frames)))
        if not 1 <= fi <= len(frames):
            return _fail("explain", f"focus_index out of range (1-{len(frames)})")
        focus_frame = frames[fi - 1]
    else:
        resolvable = [f for f in frames if f.get("source")]
        focus_frame = resolvable[-1] if resolvable else (frames[-1] if frames else None)
    focus, read_params = {}, {}
    if focus_frame is not None:
        fp = focus_frame.get("resolved") or focus_frame["file"]
        focus = {"file": fp, "line": focus_frame["line"], "func": focus_frame["func"],
                 "source": focus_frame.get("source", "")}
        read_params = {"path": fp, "filePath": fp, "line": focus_frame["line"]}
    floc = f"{focus.get('file', '')}:{focus.get('line', '')}" if focus else "none"
    verdict = f"{exc_type or '?'} -> frames={len(frames)} focus={floc}"
    return {"success": True, "mode": "explain", "verdict": verdict,
            "counts": {"exception_type": exc_type, "exception_message": exc_msg, "frame_count": len(frames)},
            "frames": frames, "rows": frames, "focus": floc, "read_params": read_params,
            "truncated": bool(truncated),
            "past_action_summary": mark_truncated(f"diagnose explain: {verdict}", truncated)}
# ------------------------------ repro ------------------------------
