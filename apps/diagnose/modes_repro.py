from __future__ import annotations
"""diagnose modes_repro: _mode_repro (split from handler.py, issue #349)."""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text, mark_truncated
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

from apps.diagnose._shared import *  # noqa: F401,F403

def _mode_repro(p, cfg, n):
    opt = _opts(p)
    exc, msg, frames, focus_line, frame_file = _decode_tb(p)
    max_lines = _int(opt.get("max_source_lines", 120), 120, 1, 400)
    max_stubs = _int(opt.get("max_stubs", 12), 12, 1, 30)
    style = str(opt.get("style", "bare")).strip().lower()
    if style not in ("bare", "pytest"):
        raise ValueError("style must be 'bare' or 'pytest'")
    source, start, resolved, raw_path, src_tr, focus_line = _acquire_source(p, cfg, focus_line, max_lines)
    info = _analyze_ast(source, start, focus_line)
    stubs, needs, hints, inf_tr = _infer_stubs(exc, msg, info["failing_line"], info, max_stubs, n)
    code, code_tr = _emit_code(info, stubs, exc, style, n)
    ready = not needs
    focus_file = resolved or raw_path or frame_file
    focus = f"{focus_file}:{focus_line} in {info['function']}" if focus_file else f"{focus_line} in {info['function']}"
    sandbox = (_paste({"code": code, "confirm": True, "timeout_ms": 3000, "max_lines": 50}) if ready
               else "Fill the TODO placeholders in `code` first, then paste into python_sandbox.")
    scaffold = (_paste({"symbol": info["function"], "signature": info["signature"] or f"def {info['function']}()",
                        "framework": "pytest", "cases": ["raises"]}) if not info["is_module"] else "")
    truncated = bool(src_tr or inf_tr or code_tr or len(frames) >= 30)
    return {"success": True, "mode": "repro", "verdict": f"ready={str(ready).lower()} needs={len(needs)}",
            "counts": {"exception_type": exc, "needs": len(needs), "stubs": len(stubs)},
            "ready": ready, "code": code, "focus": focus, "rows": needs,
            "read_params": _paste({"filePath": focus_file}) if focus_file else "",
            "sandbox_params": sandbox, "scaffold_params": scaffold, "shrink_hints": hints,
            "truncated": truncated,
            "past_action_summary": mark_truncated(f"diagnose repro: ready={str(ready).lower()} needs={len(needs)} "
                                   f"focus={focus}", truncated)}
# ------------------------------ cluster ------------------------------
