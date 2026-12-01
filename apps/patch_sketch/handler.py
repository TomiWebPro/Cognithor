"""Read-only fix-sketch builder for the coding loop.

From a bug_repro/traceback_explain-shaped diagnosis plus bounded source (inline
or a path-guarded read), locate the focus function via AST (parse only, never
execute) and emit an *inert* unified-diff sketch, capped behavior-change
concerns and ready-to-paste test_scaffold/patch_apply/read_from_file params.
A concrete replacement flips ``ready=true``; without one the sketch is an
honest TODO template. Nothing here is executed, written or applied. Only
core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import ast
import json
import re
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated
from apps._lib.path_guard import (PathAccessError, path_error_result, resolve_fs_path,
                                  service_path_error)
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "patch_sketch"

_MAX_SOURCE_LINES = 400
_MAX_DIAG_CHARS = 8000
_MAX_FILE_BYTES = 1024 * 1024
_MAX_LINE = 100_000
_MAX_CHARS = 1000
_MAX_CONCERNS = 12
_MAX_HUNK_LINES = 40
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 6_000

_RE_FOCUS = re.compile(r"^\s*(?P<file>.+?):(?P<line>\d+)\s*(?:in\s+(?P<func>.+?))?\s*$")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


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


def _fail(error: str, op: str = "build") -> dict:
    return failure_result("patch_sketch", error,
                          defaults={"op": op, "exception_type": "", "focus": "", "function": "", "failing_line": "", "sketch": "", "hunks": [], "ready": False, "concerns": [], "read_params": "", "test_params": "", "patch_params": "", "repro_params": ""},
                          summary=f"patch_sketch failed: {error}")


def _parse_focus(value) -> tuple[str, int, str]:
    """Return (file, 1-based line, func) from a str or a traceback focus dict."""
    if value is None or value == "":
        return "", 0, ""
    if isinstance(value, dict):
        name = str(value.get("file") or value.get("path") or "").strip()
        try:
            line = int(value.get("line", 0))
        except (TypeError, ValueError):
            line = 0
        func = str(value.get("func") or value.get("function") or "").strip()
        return name, (line if 1 <= line <= _MAX_LINE else 0), func
    text = str(value).strip()
    match = _RE_FOCUS.match(text)
    if match:
        return match.group("file").strip(), int(match.group("line")), (match.group("func") or "").strip()
    return "", 0, ""


def _decode_diagnosis(params: dict) -> dict:
    """Decode a diagnosis object/JSON string + inline fallbacks into one shape."""
    raw = params.get("diagnosis_json")
    data = None
    if raw not in (None, ""):
        if isinstance(raw, dict):
            data = raw
        elif isinstance(raw, str):
            try:
                data = json.loads(raw)
            except Exception as exc:
                raise ValueError(f"invalid diagnosis_json: {exc}")
        else:
            raise ValueError("diagnosis_json must be a JSON string or object")
        if not isinstance(data, dict):
            raise ValueError("diagnosis_json must decode to an object")
        data = dict(data)

    inline_exc = str(params.get("exception_type") or "").strip()
    inline_fn = str(params.get("function") or "").strip()
    inline_line = params.get("focus_line")
    has_diagnosis = bool(
        data
        or inline_exc
        or str(params.get("focus") or "").strip()
        or inline_fn
        or inline_line is not None
    )

    exc_type = message = fail_hint = diag_source = ""
    focus_file, focus_line, func = "", 0, ""
    if data is not None:
        exc_type = str(data.get("exception_type") or data.get("type") or "").strip()
        message = str(data.get("exception_message") or data.get("message") or "").strip()
        fail_hint = str(data.get("failing_line") or "").rstrip()
        if isinstance(data.get("source"), str):
            diag_source = data["source"]
        focus_file, focus_line, func = _parse_focus(data.get("focus"))
        # Issue #575: the live diagnose app nests source in focus.source and
        # frames[].source rather than at the top level — accept those so the
        # documented diagnose -> patch_sketch chain resolves.
        if not diag_source:
            focus_obj = data.get("focus")
            if isinstance(focus_obj, dict) and isinstance(focus_obj.get("source"), str):
                diag_source = focus_obj["source"]
        if not focus_line:
            frames = data.get("frames")
            if isinstance(frames, list) and frames and isinstance(frames[-1], dict):
                focus_file, focus_line, frame_fn = _parse_focus(frames[-1])
                if not func:
                    func = frame_fn
                last_frame = frames[-1]
                if not diag_source and isinstance(last_frame.get("source"), str):
                    diag_source = last_frame["source"]
        if not func:
            func = str(data.get("function") or data.get("func") or "").strip()

    # Inline fallbacks fill anything the diagnosis object did not carry.
    if not exc_type:
        exc_type = inline_exc
    if not message:
        message = str(params.get("message") or "").strip()
    if not fail_hint:
        fail_hint = str(params.get("failing_line") or "").rstrip()
    p_file, p_line, p_func = _parse_focus(params.get("focus"))
    if not focus_file:
        focus_file = p_file
    if not focus_line:
        focus_line = p_line
    if not func:
        func = p_func or inline_fn
    if inline_line is not None:
        focus_line = _coerce_int(inline_line, 0, 0, _MAX_LINE)

    return {
        "has_diagnosis": has_diagnosis,
        "exception_type": exc_type,
        "message": message,
        "focus_file": focus_file,
        "focus_line": focus_line,
        "function": func or "<module>",
        "failing_hint": fail_hint,
        "diag_source": diag_source,
    }


def _acquire_source(
    params: dict, cfg: dict, focus_line: int, diag_source: str, max_source_lines: int,
) -> tuple[str, int, str, str, bool, int]:
    """Return (source, start_line, resolved_path, raw_path, truncated, focus_line)."""
    inline = params.get("source")
    if not (isinstance(inline, str) and inline.strip()):
        inline = diag_source
    if isinstance(inline, str) and inline.strip():
        source, src_trunc, _ = truncate_text(
            inline, max_chars=max(_MAX_DIAG_CHARS, max_source_lines * 300),
        )
        lines = source.splitlines()
        if focus_line < 1 or focus_line > len(lines):
            raise ValueError(f"focus line {focus_line} beyond source ({len(lines)} lines)")
        return source, 1, "", str(params.get("path") or ""), src_trunc, focus_line

    raw_path = params.get("path")
    if not raw_path or not str(raw_path).strip():
        raise ValueError("no source: pass inline 'source' or a path-guarded 'path'")
    resolved = resolve_fs_path(raw_path, app_config=cfg, expect="file", must_exist=True)
    # Issue #534: deny service-owned/credential paths before any byte read.
    _denied = service_path_error(resolved)
    if _denied:
        raise PathAccessError(_denied)
    with open(resolved, "rb") as handle:
        data = handle.read(_MAX_FILE_BYTES + 1)
    file_trunc = len(data) > _MAX_FILE_BYTES
    if b"\0" in data[:8192]:
        raise ValueError("source file appears to be binary (NUL byte found)")
    all_lines = data.decode("utf-8", errors="replace").splitlines()
    if focus_line < 1 or focus_line > len(all_lines):
        raise ValueError(f"focus line {focus_line} beyond source file ({len(all_lines)} lines)")
    half = max_source_lines // 2
    from apps._lib.snippet import context_window
    source, src_trunc = context_window("\n".join(all_lines), focus_line - 1, mode="lines",
                                       before=half, after=half,
                                       max_chars=max(_MAX_DIAG_CHARS, max_source_lines * 300),
                                       marker=None)
    lo = max(0, focus_line - 1 - half)
    hi = min(len(all_lines), focus_line + half)
    return source, lo + 1, resolved, str(raw_path), file_trunc or src_trunc, focus_line


def _locate_function(source: str, start: int, focus_line: int) -> dict:
    """Parse (never execute) source and describe the innermost focus function."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ValueError(f"syntax error in source: {exc.msg} (line {exc.lineno})")
    lines = source.splitlines()
    rel = focus_line - start + 1  # 1-based inside `source`

    class _Funcs(ast.NodeVisitor):
        def __init__(self):
            self.nodes: list[ast.AST] = []

        def visit_FunctionDef(self, node):  # noqa: N802
            self.nodes.append(node)
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node):  # noqa: N802
            self.nodes.append(node)
            self.generic_visit(node)

    visitor = _Funcs()
    visitor.visit(tree)
    spanning = [
        node for node in visitor.nodes
        if getattr(node, "lineno", 0) <= rel <= getattr(node, "end_lineno", 0)
    ]
    node = max(spanning, key=lambda n: (n.lineno, -n.end_lineno)) if spanning else None
    failing = lines[rel - 1].rstrip() if 0 <= rel - 1 < len(lines) else ""

    if node is None:
        return {
            "function": "<module>", "failing_line": failing, "is_module": True,
            "signature": "def <module>()", "arg_names": [],
        }
    args = node.args
    names = [a.arg for a in getattr(args, "posonlyargs", [])] + [a.arg for a in args.args]
    names += [a.arg for a in args.kwonlyargs]
    return {
        "function": node.name,
        "failing_line": failing,
        "is_module": False,
        "signature": f"def {node.name}({', '.join(names)})",
        "arg_names": names,
    }


def _build_hunk(
    lines: list[str], start: int, focus_line: int, context: int, info: dict,
    replacement: str, target_file: str, exc_type: str, style: str, max_chars: int,
) -> tuple[str, list, bool]:
    """Build an inert unified-diff sketch from the bounded source window."""
    rel = focus_line - start  # 0-based index in `lines`
    lo = max(0, rel - context)
    hi = min(len(lines), rel + context + 1)
    old_start = start + lo
    old_count = hi - lo
    repl_lines = replacement.splitlines() if replacement.strip() else []
    plus_lines = ["+" + ln.rstrip() for ln in repl_lines] or [
        "+TODO: replacement for " + info["function"]
    ]
    new_count = old_count - 1 + len(plus_lines)
    header = f"@@ -{old_start},{old_count} +{old_start},{new_count} @@ {info['function']}"

    body = [" " + lines[i].rstrip() for i in range(lo, rel)]
    body.append("-" + info["failing_line"])
    body.extend(plus_lines)
    body.extend(" " + lines[i].rstrip() for i in range(rel + 1, hi))

    sketch = f"--- a/{target_file}\n+++ b/{target_file}\n{header}\n" + "\n".join(body)
    if style == "pytest":
        sketch += (
            f"\n# pytest.raises({exc_type or 'Exception'}) regression hint — "
            "add a raises case with test_scaffold"
        )
    sketch, sk_trunc, _ = truncate_text(sketch, max_chars=max(max_chars * 6, 1500))
    hunk = {
        "header": header,
        "old_line": old_start,
        "lines": [truncate_text(ln, max_chars=max_chars, marker="")[0] for ln in body[:_MAX_HUNK_LINES]],
    }
    if len(body) > _MAX_HUNK_LINES:
        hunk["lines"].append(f"... [{len(body) - _MAX_HUNK_LINES} more lines]")
        sk_trunc = True
    return sketch, [hunk], sk_trunc


def _build_concerns(
    replacement: str, ready: bool, info: dict, diagnosed_failing: str,
    max_chars: int, max_concerns: int,
) -> list:
    """Deterministic behavior-change risks to review before applying."""
    concerns: list = []

    def add(kind: str, reason: str, hint: str) -> None:
        if len(concerns) < max_concerns:
            concerns.append({
                "kind": kind,
                "reason": reason[:max_chars],
                "hint": hint[:max_chars],
            })

    repl = replacement or ""
    if not ready:
        add("todo_left", "sketch still has a TODO replacement", "fill the replacement before patch_apply")
    if "def " in repl:
        add("signature_change", "replacement redefines a function signature", "re-check callers with call_site_audit")
    if "if not" in repl or "raise " in repl:
        add("guard_clause", "replacement adds a guard or raise", "add a boundary case with test_scaffold")
    if "except Exception" in repl:
        add("broad_except", "replacement catches broad Exception", "narrow the exception type")
    if diagnosed_failing.strip() and diagnosed_failing.strip() != info["failing_line"].strip():
        add("focus_mismatch", "diagnosed failing line differs from the source focus", "confirm the hunk targets the diagnosed line")
    return concerns


def _no_diagnosis_result(diag: dict, params: dict) -> dict:
    """Succeed honestly without fabricating a fix when no diagnosis was given."""
    source = params.get("source") if isinstance(params.get("source"), str) else ""
    hint = "First build a diagnosis with diagnose (repro mode) and pass its result as diagnosis_json."
    if source.strip():
        capped, trunc, _ = truncate_text(source, max_chars=2000)
        hint = json.dumps({
            "app_id": "diagnose",
            "mode": "repro",
            "exception_type": diag["exception_type"] or "Exception",
            "line": diag["focus_line"] or 1,
            "source": capped,
        }, ensure_ascii=False)
    # Issue #436: no diagnosis supplied means no sketch was built — fail loudly.
    return {
        "success": False,
        "error": "no diagnosis supplied: build a diagnosis with diagnose (repro mode) and pass its result as diagnosis_json",
        "op": "build",
        "exception_type": diag["exception_type"],
        "focus": "",
        "function": "<module>",
        "failing_line": "",
        "sketch": "",
        "hunks": [],
        "ready": False,
        "concerns": [],
        "read_params": "",
        "test_params": "",
        "patch_params": "",
        "repro_params": hint,
        "truncated": bool(source.strip()) and len(source) > 2000,
        "past_action_summary": "patch_sketch: build -> (no diagnosis) ready=false concerns=0",
    }


def _build_result(params: dict, cfg: dict) -> dict:
    diag = _decode_diagnosis(params)
    if not diag["has_diagnosis"]:
        return _no_diagnosis_result(diag, params)
    if not diag["focus_line"]:
        raise ValueError("no focus line: pass focus='file:line', focus_line, or a diagnosis with a focus/frame")

    style = str(params.get("style") or "unified").strip().lower()
    if style not in ("unified", "pytest"):
        raise ValueError("style must be 'unified' or 'pytest'")

    max_source = _coerce_int(
        params.get("max_source_lines", cfg.get("max_source_lines", 120)), 120, 1, _MAX_SOURCE_LINES,
    )
    max_context = _coerce_int(
        params.get("context_lines", cfg.get("max_context", 3)), 3, 0, 20,
    )
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 500)), 500, 1, _MAX_CHARS,
    )

    source, start, resolved, raw_path, src_trunc, focus_line = _acquire_source(
        params, cfg, diag["focus_line"], diag["diag_source"], max_source,
    )
    info = _locate_function(source, start, focus_line)
    lines = source.splitlines()

    replacement = params.get("replacement")
    if not isinstance(replacement, str):
        replacement = ""
    ready = bool(replacement.strip())
    focus_file = resolved or raw_path or diag["focus_file"]
    target_file = str(params.get("target_file") or focus_file or "focus.py").strip().lstrip("/")
    sketch, hunks, hunk_trunc = _build_hunk(
        lines, start, focus_line, max_context, info, replacement,
        target_file, diag["exception_type"], style, max_chars,
    )
    concerns = _build_concerns(replacement, ready, info, diag["failing_hint"], max_chars, _MAX_CONCERNS)

    focus = f"{focus_file}:{focus_line}" if focus_file else f"line {focus_line}"
    failing_capped, fail_trunc, _ = truncate_text(info["failing_line"], max_chars=max_chars, marker="")

    read_params = json.dumps({"filePath": focus_file}, ensure_ascii=False) if focus_file else ""
    test_params = json.dumps({
        "symbol": info["function"],
        "signature": info["signature"],
        "framework": "pytest",
        "cases": ["raises"],
    }, ensure_ascii=False) if not info["is_module"] else ""
    patch_params = json.dumps({"diff": sketch, "dry_run": True}, ensure_ascii=False)

    truncated = bool(src_trunc or hunk_trunc or fail_trunc)
    return {
        "success": True,
        "op": "build",
        "exception_type": diag["exception_type"],
        "focus": focus,
        "function": info["function"],
        "failing_line": failing_capped,
        "sketch": sketch,
        "hunks": hunks,
        "ready": ready,
        "concerns": concerns,
        "read_params": read_params,
        "test_params": test_params,
        "patch_params": patch_params,
        "repro_params": "",
        "truncated": truncated,
        "past_action_summary": mark_truncated(
            f"patch_sketch: build -> {focus} ready={str(ready).lower()} concerns={len(concerns)}",
            truncated
        ),
    }


def _clear_result() -> dict:
    result = _fail("")
    result["success"] = True
    result["error"] = ""
    result["op"] = "clear"
    result["past_action_summary"] = "patch_sketch: cleared"
    return result


def generate_patch_sketch_interface(
    params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    request_lines: list[str] = []
    if params.get("path") or (result or {}).get("path"):
        # Issue #470: cap the display; execute keeps the full value.
        raw_path = params.get('path') or (result or {}).get('path')
        request_lines.append(f"  Path: {truncate_text(str(raw_path), max_chars=200, marker='...')[0]}")
    elif params.get("diagnosis_json"):
        request_lines.append("  Input: diagnosis_json")
    elif params.get("source"):
        request_lines.append("  Input: inline source")

    def success_lines(res: dict):
        if not res.get("focus") and not res.get("sketch") and not res.get("concerns"):
            return ["  (no sketch — execute with a diagnosis to build one)"]
        lines = [
            f"  Focus: {res.get('focus', '')} in {res.get('function', '')}  "
            f"Ready: {'yes' if res.get('ready') else 'no'}",
        ]
        failing = res.get("failing_line", "")
        if failing:
            lines.append(f"  Failing: {failing[:160]}")
        sketch = res.get("sketch", "")
        if sketch:
            preview, pre_trunc, _, _ = truncate_lines(sketch, max_lines=14, max_chars=1600)
            lines.append("  Sketch:")
            lines.extend("    " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("    ... (sketch truncated)")
        concerns = res.get("concerns", [])
        lines.append(f"  Concerns: {len(concerns)}")
        for concern in concerns[:6]:
            lines.append(f"    - [{concern.get('kind', '')}] {concern.get('hint', '')[:120]}")
        handoffs = [k for k in ("read_params", "test_params", "patch_params", "repro_params") if res.get(k)]
        if handoffs:
            lines.append("  Hand-offs: " + ", ".join(handoffs))
        if res.get("truncated"):
            lines.append("  (capped: source/sketch/chars)")
        return lines

    interface = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"op": "build", "diagnosis_json": <diagnose repro result>, "source": "..."}.',
    )
    capped, _, _, _ = truncate_lines(
        interface, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
    )
    return capped


class PatchSketchHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_patch_sketch_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or "build").strip().lower()
        if op == "clear":
            result = _clear_result()
        elif op == "build":
            try:
                result = _build_result(params, cfg)
            except Exception as exc:
                result = path_error_result(exc, params.get("path", "")) if params.get("path") else _fail(str(exc))
        else:
            result = _fail(f"unknown op: {op}")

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
        return action_summary(result, "patch_sketch", (
            f"patch_sketch: {result.get('op', 'build')} -> {result.get('focus', '')} "
            f"ready={str(result.get('ready', False)).lower()} concerns={len(result.get('concerns', []))}"
        ))
