"""Read-only reproduction-sketch builder for the coding loop.

From a traceback_explain-shaped result plus bounded source (inline or a
path-guarded read), find the focus function via AST (parse only, never execute),
infer stub argument values, and emit an inert repro snippet. The emitted code is
a *string output only*: this app never passes it to an interpreter. Only
core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import ast
import json
import math
import re
import textwrap
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "bug_repro"

_MAX_SOURCE_LINES = 400
_MAX_STUBS = 30
_MAX_CHARS = 1000
_MAX_LINE = 100_000
_MAX_TB_CHARS = 8_000
_MAX_FILE_BYTES = 1024 * 1024
_MAX_FRAMES = 30
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 6_000

# Exception names that python_sandbox exposes as safe builtins (so a `bare`
# sketch can actually reproduce them there). Anything else falls back to
# `Exception` in the emitted except clause.
_SANDBOX_EXC = {
    "ValueError", "TypeError", "KeyError", "IndexError", "ZeroDivisionError",
    "NameError", "RuntimeError", "StopIteration", "AssertionError", "ImportError",
    "OverflowError", "AttributeError", "ArithmeticError", "LookupError", "OSError",
    "Warning", "Exception", "BaseException",
}

# Sequence-shaped argument names used for IndexError stubbing.
_SEQ_NAMES = {
    "items", "item", "lst", "list", "arr", "array", "seq", "sequence", "data",
    "values", "value", "xs", "ys", "rows", "elements", "collection", "buf",
    "content", "s", "l", "a", "b",
}

_RE_QUOTED = re.compile(r"'([^']*)'|\"([^\"]*)\"")
_RE_NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.])")
_RE_BOOL = re.compile(r"\b(True|False|true|false)\b")
_RE_NONE = re.compile(r"\b(None|null)\b")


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


def _fail(error: str) -> dict:
    return {
        "success": False,
        "error": error,
        "op": "build",
        "exception_type": "",
        "message": "",
        "focus": "",
        "function": "",
        "failing_line": "",
        "code": "",
        "stubs": {},
        "needs": [],
        "ready": False,
        "read_params": "",
        "sandbox_params": "",
        "scaffold_params": "",
        "shrink_hints": [],
        "truncated": False,
        "past_action_summary": f"bug_repro failed: {error}",
    }


def _literal_ok(value) -> bool:
    """JSON-serializable literal only; reject NaN/inf."""
    if isinstance(value, float):
        return math.isfinite(value)
    if value is None or isinstance(value, (bool, int, str)):
        return True
    if isinstance(value, (list, tuple)):
        return all(_literal_ok(v) for v in value)
    if isinstance(value, dict):
        return all(isinstance(k, str) and _literal_ok(v) for k, v in value.items())
    return False


def _decode_traceback(params: dict) -> tuple[str, str, list[dict], int, str]:
    """Return (exception_type, message, frames, focus_line, frame_file)."""
    raw = params.get("traceback_json")
    data = None
    if raw not in (None, ""):
        if isinstance(raw, (dict, list)):
            data = raw
        elif isinstance(raw, str):
            try:
                data = json.loads(raw)
            except Exception as e:
                raise ValueError(f"invalid traceback_json: {e}")
        else:
            raise ValueError("traceback_json must be a JSON string or object")
        if not isinstance(data, dict):
            raise ValueError("traceback_json must decode to an object")

    if data is not None:
        exc_type = str(data.get("exception_type") or data.get("type") or "").strip()
        message = str(data.get("message") or data.get("exception_message") or "").strip()
        raw_frames = data.get("frames")
        tb_focus = data.get("focus_index", -1)
    else:
        exc_type = str(params.get("exception_type") or "").strip()
        message = str(params.get("message") or "").strip()
        raw_frames = None
        tb_focus = params.get("focus_index", -1)

    if not exc_type:
        raise ValueError("no exception_type supplied (pass exception_type or traceback_json)")

    # An explicit top-level focus_index overrides one embedded in traceback_json.
    if params.get("focus_index") is not None:
        tb_focus = params.get("focus_index")

    if raw_frames is not None:
        if not isinstance(raw_frames, list) or not raw_frames:
            raise ValueError("frames must be a non-empty list")
        frames = []
        for fr in raw_frames:
            if not isinstance(fr, dict):
                raise ValueError("each frame must be an object")
            try:
                line = int(fr.get("line"))
            except (TypeError, ValueError):
                raise ValueError("each frame needs an integer 'line'")
            if line < 1 or line > _MAX_LINE:
                raise ValueError("frame line out of range")
            frames.append({
                "file": str(fr.get("file") or fr.get("path") or "").strip(),
                "line": line,
                "func": str(fr.get("func") or fr.get("function") or "").strip(),
                "source_line": str(fr.get("source_line") or fr.get("source") or "").strip(),
            })
        if len(frames) > _MAX_FRAMES:
            frames = frames[:_MAX_FRAMES]
        try:
            focus_idx = int(tb_focus)
        except (TypeError, ValueError):
            focus_idx = -1
        if focus_idx < 0:
            focus_idx = len(frames) - 1
        if focus_idx >= len(frames):
            raise ValueError(f"focus_index out of range (0-{len(frames) - 1})")
        frame = frames[focus_idx]
        return exc_type, message, frames, frame["line"], frame["file"]

    # Inline fallback path: a single synthetic frame from exception_type/line.
    try:
        line = int(params.get("line", 0))
    except (TypeError, ValueError):
        line = 0
    if line < 1 or line > _MAX_LINE:
        raise ValueError("no frames supplied and 'line' is missing/out of range (1-100000)")
    return exc_type, message, [], line, ""


def _acquire_source(
    params: dict, cfg: dict, focus_line: int, max_source_lines: int,
) -> tuple[str, int, str, str, bool, int]:
    """Return (source, start_line, resolved_path, frame_file, truncated, focus_line).

    The returned focus_line is the effective (clamped) line so AST analysis and
    the reported focus agree with the bounded source that was actually parsed.
    """
    inline = params.get("source")
    if isinstance(inline, str) and inline.strip():
        source, src_trunc, _ = truncate_text(
            inline, max_chars=max(_MAX_TB_CHARS, max_source_lines * 300),
        )
        lines = source.splitlines()
        start = 1
        if focus_line > len(lines):
            focus_line = max(1, len(lines))
        return source, start, "", str(params.get("path") or ""), src_trunc, focus_line

    raw_path = params.get("path")
    if not raw_path or not str(raw_path).strip():
        raise ValueError("no source: pass inline 'source' or a path-guarded 'path'")

    resolved = resolve_fs_path(raw_path, app_config=cfg, expect="file", must_exist=True)
    with open(resolved, "rb") as fh:
        data = fh.read(_MAX_FILE_BYTES + 1)
    file_trunc = len(data) > _MAX_FILE_BYTES
    if b"\0" in data[:8192]:
        raise ValueError("source file appears to be binary (NUL byte found)")
    all_lines = data.decode("utf-8", errors="replace").splitlines()
    half = max_source_lines // 2
    lo = max(0, focus_line - 1 - half)
    hi = min(len(all_lines), focus_line + half)
    window = all_lines[lo:hi]
    if not window:
        raise ValueError("focus line out of range for source file")
    start = lo + 1
    window_trunc = lo > 0 or hi < len(all_lines)
    source, src_trunc, _ = truncate_text(
        "\n".join(window), max_chars=max(_MAX_TB_CHARS, max_source_lines * 300),
    )
    return source, start, resolved, str(raw_path), file_trunc or src_trunc or window_trunc, focus_line


def _analyze_ast(source: str, start: int, focus_line: int) -> dict:
    """Parse (never execute) source and describe the focus function/statement."""
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise ValueError(f"syntax error in source: {e.msg} (line {e.lineno})")

    lines = source.splitlines()
    rel_line = focus_line - start + 1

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
        n for n in visitor.nodes
        if getattr(n, "lineno", 0) <= rel_line <= getattr(n, "end_lineno", 0)
    ]
    node = max(spanning, key=lambda n: (n.lineno, -n.end_lineno)) if spanning else None

    def line_text(lineno: int) -> str:
        idx = lineno - 1
        return lines[idx].strip() if 0 <= idx < len(lines) else ""

    if node is not None:
        a = node.args
        pos = list(getattr(a, "posonlyargs", [])) + list(a.args)
        kwonly = list(a.kwonlyargs)
        defaults: dict[str, object] = {}
        pos_defaults = [None] * (len(pos) - len(a.defaults)) + list(a.defaults)
        for arg, default in zip(pos, pos_defaults):
            if default is not None:
                try:
                    val = ast.literal_eval(default)
                    if _literal_ok(val):
                        defaults[arg.arg] = val
                except Exception:
                    pass
        for arg, default in zip(kwonly, a.kw_defaults):
            try:
                val = ast.literal_eval(default)
                if _literal_ok(val):
                    defaults[arg.arg] = val
            except Exception:
                pass
        names = [arg.arg for arg in pos] + [arg.arg for arg in kwonly]
        func_name = node.name
        lo = max(1, node.lineno)
        hi = max(lo, node.end_lineno or lo)
        func_src = textwrap.dedent("\n".join(lines[lo - 1:hi]))
        sig_parts = list(names)
        for nm in names:
            if nm in defaults:
                sig_parts[sig_parts.index(nm)] = f"{nm}={defaults[nm]!r}"
        signature = f"def {func_name}({', '.join(sig_parts)})"
        failing = line_text(rel_line)
        return {
            "function": func_name,
            "signature": signature,
            "arg_names": names,
            "defaults": defaults,
            "func_src": func_src,
            "failing_line": failing,
            "is_module": False,
        }

    failing = line_text(rel_line)
    module_src = textwrap.dedent(source)
    return {
        "function": "<module>",
        "signature": "",
        "arg_names": [],
        "defaults": {},
        "func_src": module_src,
        "failing_line": failing,
        "is_module": True,
    }


def _message_literals(message: str) -> list:
    found: list = []
    for m in _RE_QUOTED.finditer(message):
        found.append(m.group(1) if m.group(1) is not None else m.group(2))
    for m in _RE_NUMBER.finditer(message):
        try:
            val = float(m.group(0)) if "." in m.group(0) else int(m.group(0))
        except ValueError:
            continue
        if _literal_ok(val):
            found.append(val)
    for m in _RE_BOOL.finditer(message):
        found.append(m.group(1).lower() == "true")
    for m in _RE_NONE.finditer(message):
        found.append(None)
    return found


def _infer_stubs(
    exc_type: str, message: str, failing: str, info: dict, max_stubs: int, max_chars: int,
) -> tuple[dict, list, list, bool]:
    """Infer concrete stubs in priority order; unresolved args become needs."""
    arg_names = info["arg_names"]
    defaults = info["defaults"]
    stubs: dict = {}
    needs: list[dict] = []
    hints: list[str] = []
    truncated = False

    # Priority 1: literal signature defaults.
    for nm in arg_names:
        if nm in defaults and len(stubs) < max_stubs:
            stubs[nm] = defaults[nm]

    # Exception-specific inference (concrete runtime evidence).
    literals = _message_literals(message)
    if exc_type == "IndexError":
        for nm in arg_names:
            if nm not in stubs and len(stubs) < max_stubs:
                if nm.lower() in _SEQ_NAMES or any(nm.lower() in s for s in _SEQ_NAMES):
                    stubs[nm] = []
                    hints.append(f"stub {nm}=[] (empty sequence reproduces the out-of-range index)")
        idxs = _RE_NUMBER.findall(failing)
        if idxs:
            hints.append(f"out-of-range index {idxs[0]} in failing line — shrink to len(sequence) or stub")
    elif exc_type == "ZeroDivisionError":
        for nm in arg_names:
            if nm not in stubs and len(stubs) < max_stubs:
                if "div" in nm.lower() or "den" in nm.lower() or "b" == nm.lower():
                    stubs[nm] = 0
                    hints.append(f"stub {nm}=0 reproduces division by zero")
    elif exc_type == "KeyError":
        for nm in arg_names:
            if nm not in stubs and len(stubs) < max_stubs:
                if any(k in nm.lower() for k in ("dict", "data", "map", "d", "obj")):
                    stubs[nm] = {}
                    hints.append(f"stub {nm}={{}} reproduces the missing key")

    # Priority 2: quoted/number/bool/None literals from the exception message,
    # assigned positionally to still-unresolved arguments.
    if literals:
        for nm in arg_names:
            if nm in stubs or not literals or len(stubs) >= max_stubs:
                continue
            stubs[nm] = literals.pop(0)

    # Priority 3: a lone literal constant in the failing statement matched to a
    # single unresolved argument.
    if failing and len(arg_names) == 1 and arg_names[0] not in stubs:
        try:
            expr = ast.parse(failing.lstrip(), mode="eval")
            consts = [
                n.value for n in ast.walk(expr)
                if isinstance(n, ast.Constant) and _literal_ok(n.value)
            ]
            if len(consts) == 1:
                stubs[arg_names[0]] = consts[0]
                hints.append(
                    f"stub {arg_names[0]}={consts[0]!r} from the failing statement literal"
                )
        except SyntaxError:
            pass

    # Anything unresolved becomes a need / TODO placeholder.
    for nm in arg_names:
        if nm in stubs:
            continue
        if len(needs) < max_stubs:
            needs.append({
                "name": nm,
                "reason": "no literal default or message/statement stub inferred",
                "value_hint": f"provide a concrete value for {nm}",
            })
        else:
            truncated = True

    if len(stubs) + len(needs) > max_stubs:
        truncated = True
    for hint in hints:
        if len(hint) > max_chars:
            truncated = True

    # Generic shrink hints from the failing statement.
    named = [nm for nm in arg_names if nm in failing]
    if len(named) > 1:
        hints.append(f"failing line uses {', '.join(named)} — stub unrelated locals")
    if len(failing) > max_chars // 2:
        truncated = True
        hints.append("long failing statement — drop surrounding lines in the repro")

    return stubs, needs, hints[:max_stubs], truncated


def _emit_code(
    info: dict, stubs: dict, needs: list, exc_type: str, style: str, max_chars: int,
) -> tuple[str, bool]:
    """Build an inert repro snippet string (never executed here)."""
    safe_exc = exc_type if exc_type in _SANDBOX_EXC else "Exception"
    assigns: list[str] = []
    for nm in info["arg_names"]:
        if nm in stubs:
            assigns.append(f"{nm} = {stubs[nm]!r}")
        else:
            assigns.append(f"{nm} = TODO: {nm}")
    assign_lines = "\n".join(assigns)
    src = info["func_src"].strip("\n")
    entry = info["function"]

    if style == "pytest":
        if info["is_module"]:
            body = textwrap.indent(src or "pass", "    ")
            preamble = ""
        else:
            call = f"{entry}({', '.join(info['arg_names'])})"
            preamble = src + "\n\n" if src else ""
            body = textwrap.indent(
                assign_lines + "\n"
                + f"with pytest.raises({safe_exc}):\n    {call}",
                "    ",
            )
        code = (
            "import pytest\n\n"
            + preamble
            + f"def test_repro_{re.sub(r'\\W', '_', entry)}():\n"
            + body
        )
    else:
        if info["is_module"]:
            call_block = src or "pass"
        else:
            call_block = (
                (src + "\n\n" if src else "")
                + assign_lines + "\n"
                + f"{entry}({', '.join(info['arg_names'])})"
            )
        code = (
            f"try:\n{textwrap.indent(call_block, '    ')}\n"
            f"except {safe_exc} as e:\n    print({safe_exc + ': '!r}, e)"
        )

    capped, trunc, _ = truncate_text(code, max_chars=max_chars)
    return capped, trunc


def _build_result(params: dict, cfg: dict) -> dict:
    exc_type, message, frames, focus_line, frame_file = _decode_traceback(params)
    msg_capped, msg_trunc, _ = truncate_text(message, max_chars=500, marker="")

    max_source = _coerce_int(
        params.get("max_source_lines", cfg.get("max_source_lines", 120)), 120, 1, _MAX_SOURCE_LINES,
    )
    max_stubs = _coerce_int(
        params.get("max_stubs", cfg.get("max_stubs", 12)), 12, 1, _MAX_STUBS,
    )
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 500)), 500, 1, _MAX_CHARS,
    )
    style = str(params.get("style") or "bare").strip().lower()
    if style not in ("bare", "pytest"):
        raise ValueError("style must be 'bare' or 'pytest'")

    source, start, resolved, raw_path, src_trunc, focus_line = _acquire_source(
        params, cfg, focus_line, max_source,
    )
    info = _analyze_ast(source, start, focus_line)
    stubs, needs, shrink_hints, inf_trunc = _infer_stubs(
        exc_type, message, info["failing_line"], info, max_stubs, max_chars,
    )
    code, code_trunc = _emit_code(info, stubs, needs, exc_type, style, max_chars)
    ready = not needs

    focus_file = resolved or raw_path or frame_file
    focus = f"{focus_file}:{focus_line} in {info['function']}" if focus_file else f"{focus_line} in {info['function']}"
    failing_capped, fail_trunc, _ = truncate_text(
        info["failing_line"], max_chars=max_chars, marker="",
    )

    read_params = json.dumps({"filePath": focus_file}, ensure_ascii=False) if focus_file else ""
    if ready:
        sandbox_params = json.dumps({
            "code": code, "confirm": True, "timeout_ms": 3000, "max_lines": 50,
        }, ensure_ascii=False)
    else:
        sandbox_params = "Fill the TODO placeholders in `code` first, then paste it into python_sandbox."
    scaffold_params = json.dumps({
        "symbol": info["function"],
        "signature": info["signature"] or f"def {info['function']}()",
        "framework": "pytest",
        "cases": ["raises"],
    }, ensure_ascii=False) if not info["is_module"] else ""

    truncated = bool(src_trunc or msg_trunc or fail_trunc or inf_trunc or code_trunc)
    return {
        "success": True,
        "op": "build",
        "exception_type": exc_type,
        "message": msg_capped,
        "focus": focus,
        "function": info["function"],
        "failing_line": failing_capped,
        "code": code,
        "stubs": stubs,
        "needs": needs,
        "ready": ready,
        "read_params": read_params,
        "sandbox_params": sandbox_params,
        "scaffold_params": scaffold_params,
        "shrink_hints": shrink_hints,
        "truncated": truncated,
        "past_action_summary": (
            f"bug_repro: ready={str(ready).lower()} needs={len(needs)} focus={focus}"
            + (" (truncated)" if truncated else "")
        ),
    }


def _clear_result() -> dict:
    r = _fail("")
    r["success"] = True
    r["error"] = ""
    r["op"] = "clear"
    r["past_action_summary"] = "bug_repro: cleared"
    return r


def generate_bug_repro_interface(
    params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("path") or (result or {}).get("path"):
        request_lines.append(f"  Path: {params.get('path') or (result or {}).get('path')}")
    elif params.get("traceback_json"):
        request_lines.append("  Input: traceback_json")
    elif params.get("exception_type"):
        request_lines.append(f"  Input: {params.get('exception_type')}")

    def success_lines(res: dict):
        lines = [
            f"  Exception: {res.get('exception_type', '')}  "
            f"Focus: {res.get('focus', '')}  "
            f"Ready: {'yes' if res.get('ready') else 'no'}"
        ]
        failing = res.get("failing_line", "")
        if failing:
            lines.append(f"  Failing: {failing[:160]}")
        needs = res.get("needs", [])
        if needs:
            lines.append(f"  Needs ({len(needs)}):")
            for need in needs[:8]:
                lines.append(f"    - {need.get('name', '')}: {need.get('value_hint', '')}")
        code = res.get("code", "")
        if code:
            preview, pre_trunc, _, _ = truncate_lines(code, max_lines=16, max_chars=1800)
            lines.append("  Repro:")
            lines.extend("    " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("    ... (repro truncated)")
        hints = res.get("shrink_hints", [])
        if hints:
            lines.append("  Shrink: " + " | ".join(str(h) for h in hints[:3])[:240])
        if res.get("truncated"):
            lines.append("  (capped: source/stubs/chars)")
        return lines

    interface = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"traceback_json": "<traceback_explain result>", "source": "..."}.',
    )
    capped, _, _, _ = truncate_lines(interface, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS)
    return capped


class BugReproHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_bug_repro_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or "build").strip().lower()
        if op == "clear":
            result = _clear_result()
        elif op == "build":
            try:
                result = _build_result(params, cfg)
            except Exception as e:
                result = path_error_result(e, params.get("path", "")) if params.get("path") else _fail(str(e))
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
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"bug_repro failed: {result.get('error', 'unknown error')}"
        return (
            f"bug_repro: ready={str(result.get('ready', False)).lower()} "
            f"needs={len(result.get('needs', []))} focus={result.get('focus', '')}"
        )
