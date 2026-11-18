"""Read-only AST test-quality gate for the coding loop.

Parse bounded test source (inline text, a path-guarded .py file, or a list of
units) with ``ast`` — never execute it — and classify every ``test_*`` function
by the strength of its assertions: ``no_assert``, ``placeholder``, ``trivial``,
``broad_raises`` or ``ok``. Emit capped rows, per-verdict counts, a trustworthy
flag, a read_from_file focus hint and a ready-to-paste test_scaffold sketch.
Only core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import ast
import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "assertion_audit"

_MAX_FILE_BYTES = 1024 * 1024
_MAX_SOURCE_CHARS = 8000
_MAX_FILES = 60
_MAX_TESTS = 200
_MAX_ROWS = 50
_MAX_CHARS = 500
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 6_000

_PLACEHOLDER_MARKERS = ("TODO: expected", "TODO: arrange")
_CASE_SUFFIXES = ("_none_empty", "_boundary", "_happy", "_raises")

# Highest priority first: a placeholder test is never trustworthy, then a test
# with no assertion, then trivial asserts, then broad Exception raises.
_VERDICT_PRIORITY = {
    "placeholder": 5,
    "no_assert": 4,
    "trivial": 3,
    "broad_raises": 2,
    "ok": 1,
}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _coerce_bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off"):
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


def _fail(error: str, op: str = "audit") -> dict:
    return {
        "success": False,
        "error": error,
        "op": op,
        "tests_scanned": 0,
        "ok_count": 0,
        "no_assert_count": 0,
        "placeholder_count": 0,
        "trivial_count": 0,
        "broad_raises_count": 0,
        "trustworthy": False,
        "rows": [],
        "read_params": "",
        "scaffold_params": "",
        "truncated": False,
        "past_action_summary": f"assertion_audit failed: {error}",
    }


def _clear_result() -> dict:
    result = _fail("")
    result["success"] = True
    result["op"] = "clear"
    result["past_action_summary"] = "assertion_audit: cleared"
    return result


def _read_file_unit(raw_path, cfg: dict, max_chars: int) -> tuple[str, bool]:
    resolved = resolve_fs_path(raw_path, app_config=cfg, expect="file", must_exist=True)
    with open(resolved, "rb") as fh:
        data = fh.read(_MAX_FILE_BYTES + 1)
    file_trunc = len(data) > _MAX_FILE_BYTES
    if b"\0" in data[:8192]:
        raise ValueError("test source file appears to be binary (NUL byte found)")
    text, text_trunc, _ = truncate_text(
        data.decode("utf-8", errors="replace"),
        max_chars=max(_MAX_SOURCE_CHARS, max_chars * 8),
    )
    return text, file_trunc or text_trunc


def _decode_units(params: dict, cfg: dict, max_files: int, max_chars: int) -> tuple[list[dict], bool]:
    """Return (units, truncated) where each unit is {path, source}."""
    inline = params.get("source")
    if isinstance(inline, str) and inline.strip():
        text, trunc, _ = truncate_text(
            inline, max_chars=max(_MAX_SOURCE_CHARS, max_chars * 8),
        )
        return [{"path": "", "source": text}], trunc

    raw_path = params.get("path")
    if raw_path and str(raw_path).strip():
        text, trunc = _read_file_unit(raw_path, cfg, max_chars)
        return [{"path": str(raw_path), "source": text}], trunc

    raw_json = params.get("tests_json")
    if raw_json not in (None, "", []):
        if isinstance(raw_json, (list, dict)):
            data = raw_json
        elif isinstance(raw_json, str):
            try:
                data = json.loads(raw_json)
            except Exception as e:
                raise ValueError(f"invalid tests_json: {e}")
        else:
            raise ValueError("tests_json must be a JSON string or a list")
        if not isinstance(data, list):
            raise ValueError("tests_json must decode to a list")

        units: list[dict] = []
        truncated = len(data) > max_files
        for item in data[:max_files]:
            if not isinstance(item, dict):
                raise ValueError("each tests_json unit must be an object")
            src = item.get("source")
            unit_path = str(item.get("path") or item.get("file") or "")
            if isinstance(src, str) and src.strip():
                text, t, _ = truncate_text(
                    src, max_chars=max(_MAX_SOURCE_CHARS, max_chars * 8),
                )
            elif unit_path:
                text, t = _read_file_unit(unit_path, cfg, max_chars)
            else:
                raise ValueError("each tests_json unit needs 'source' or 'path'")
            units.append({"path": unit_path, "source": text})
            truncated = truncated or t
        return units, truncated

    raise ValueError("no input: pass 'source', 'path' or 'tests_json'")


def _dotted_name(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _collect_assertions(root: ast.AST) -> list[tuple[str, ast.AST]]:
    """Collect ast.Assert, assert* calls and raises context managers in a test.

    Nested test_* defs are skipped so one test's assertions are not credited to
    another. Nodes are de-duplicated by identity (self.assertRaises is both an
    assert* call and a raises manager).
    """
    found: dict[int, tuple[str, ast.AST]] = {}

    class _Collector(ast.NodeVisitor):
        def visit_FunctionDef(self, node):  # noqa: N802
            if node is not root and node.name.startswith("test"):
                return
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node):  # noqa: N802
            if node is not root and node.name.startswith("test"):
                return
            self.generic_visit(node)

        def visit_Assert(self, node):  # noqa: N802
            found[id(node)] = ("assert", node)
            self.generic_visit(node)

        def visit_Call(self, node):  # noqa: N802
            func = node.func
            name = ""
            dotted = ""
            if isinstance(func, ast.Attribute):
                name, dotted = func.attr, _dotted_name(func)
            elif isinstance(func, ast.Name):
                name = dotted = func.id
            if name.startswith("assert"):
                found[id(node)] = ("assert_call", node)
            if name in ("raises", "assertRaises") and (
                name == "assertRaises" or "pytest" in dotted
            ):
                found[id(node)] = ("raises", node)
            self.generic_visit(node)

    _Collector().visit(root)
    return list(found.values())


def _is_self_compare(node) -> bool:
    if not isinstance(node, ast.Compare) or len(node.ops) != 1 or len(node.comparators) != 1:
        return False
    left = ast.dump(node.left, include_attributes=False)
    right = ast.dump(node.comparators[0], include_attributes=False)
    return left == right


def _trivial_reason(kind: str, node) -> str:
    if kind == "assert":
        test = node.test
        if isinstance(test, ast.Constant) and test.value is not None:
            return f"assert {test.value!r}"
        if _is_self_compare(test):
            return "self-comparison (x == x)"
    if kind == "assert_call":
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        args = node.args
        if name in ("assertTrue", "assertFalse") and len(args) == 1 and isinstance(args[0], ast.Constant):
            return f"{name}({args[0].value!r})"
        if name == "assertEqual" and len(args) >= 2 and (
            ast.dump(args[0], include_attributes=False) == ast.dump(args[1], include_attributes=False)
        ):
            return "assertEqual with identical operands"
    return ""


def _is_broad_raises(kind: str, node) -> bool:
    if kind != "raises" or not node.args:
        return False
    exc = node.args[0]
    if isinstance(exc, ast.Name):
        return exc.id in ("Exception", "BaseException")
    if isinstance(exc, ast.Attribute):
        return exc.attr in ("Exception", "BaseException")
    return False


def _find_test_functions(tree, include_unittest: bool) -> list[ast.AST]:
    found: list[ast.AST] = []

    class _Finder(ast.NodeVisitor):
        def __init__(self):
            self.class_stack: list[ast.AST] = []

        def visit_ClassDef(self, node):  # noqa: N802
            self.class_stack.append(node)
            self.generic_visit(node)
            self.class_stack.pop()

        def visit_FunctionDef(self, node):  # noqa: N802
            if node.name.startswith("test") and (include_unittest or not self.class_stack):
                found.append(node)
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node):  # noqa: N802
            if node.name.startswith("test") and (include_unittest or not self.class_stack):
                found.append(node)
            self.generic_visit(node)

    _Finder().visit(tree)
    found.sort(key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0)))
    return found


def _analyze_unit(source: str, path: str, include_unittest: bool,
                  max_tests: int, max_chars: int) -> tuple[list[dict], bool]:
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise ValueError(f"syntax error in test source: {e.msg} (line {e.lineno})")

    lines = source.splitlines()
    functions = _find_test_functions(tree, include_unittest)
    truncated = len(functions) > max_tests
    rows: list[dict] = []

    for node in functions[:max_tests]:
        assertions = _collect_assertions(node)
        lo = max(1, int(getattr(node, "lineno", 1))) - 1
        hi = min(len(lines), int(getattr(node, "end_lineno", lo + 1)))
        window = "\n".join(lines[lo:hi])

        issues: list[str] = []
        reasons: list[str] = []
        if any(marker in window for marker in _PLACEHOLDER_MARKERS):
            issues.append("placeholder")
            reasons.append("unfilled TODO: expected/TODO: arrange placeholder")
        if not assertions:
            issues.append("no_assert")
            reasons.append("no assertion in test body")
        trivial = [r for r in (_trivial_reason(kind, n) for kind, n in assertions) if r]
        if trivial:
            issues.append("trivial")
            reasons.append("trivial assertion: " + trivial[0])
        if any(_is_broad_raises(kind, n) for kind, n in assertions):
            issues.append("broad_raises")
            reasons.append("broad Exception/BaseException raises")

        verdict = max(issues, key=lambda i: _VERDICT_PRIORITY[i]) if issues else "ok"
        reason = reasons[0] if reasons else "non-trivial assertion present"
        reason, r_trunc, _ = truncate_text(reason, max_chars=max_chars, marker="")
        truncated = truncated or r_trunc
        rows.append({
            "file": path,
            "line": int(getattr(node, "lineno", 1)),
            "test": node.name,
            "assertions": len(assertions),
            "verdict": verdict,
            "issues": issues[:5],
            "reason": reason,
        })
    return rows, truncated


def _scaffold_symbol(test_name: str) -> str:
    symbol = re.sub(r"^test_+", "", test_name)
    for suffix in _CASE_SUFFIXES:
        if symbol.endswith(suffix):
            symbol = symbol[:-len(suffix)]
            break
    return symbol or "value"


def _scaffold_params_for(test_name: str, max_chars: int) -> str:
    symbol = _scaffold_symbol(test_name)
    sketch = json.dumps({
        "symbol": symbol,
        "signature": f"def {symbol}()",
        "framework": "pytest",
        "cases": ["happy", "none_empty", "boundary", "raises"],
    }, ensure_ascii=False)
    capped, _, _ = truncate_text(sketch, max_chars=max(40, max_chars * 2))
    return capped


def _build_result(params: dict, cfg: dict) -> dict:
    max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 20)), 20, 1, _MAX_FILES)
    max_tests = _coerce_int(params.get("max_tests", cfg.get("max_tests", 80)), 80, 1, _MAX_TESTS)
    max_rows = _coerce_int(params.get("max_rows", cfg.get("max_rows", 30)), 30, 1, _MAX_ROWS)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 240)), 240, 1, _MAX_CHARS)
    include_unittest = _coerce_bool(
        params.get("include_unittest", cfg.get("include_unittest", True)), True,
    )

    units, units_trunc = _decode_units(params, cfg, max_files, max_chars)
    all_rows: list[dict] = []
    tests_trunc = False
    for unit in units:
        rows, t = _analyze_unit(
            unit["source"], unit["path"], include_unittest, max_tests, max_chars,
        )
        all_rows.extend(rows)
        tests_trunc = tests_trunc or t

    counts = {verdict: 0 for verdict in _VERDICT_PRIORITY}
    for row in all_rows:
        counts[row["verdict"]] = counts[row["verdict"]] + 1

    tests_scanned = len(all_rows)
    rows_trunc = len(all_rows) > max_rows
    rows = all_rows[:max_rows]
    ok_count = counts["ok"]
    trustworthy = tests_scanned > 0 and ok_count == tests_scanned

    first_issue = next((r for r in rows if r["verdict"] != "ok"), None)
    read_params = (
        json.dumps({"filePath": first_issue["file"], "line": first_issue["line"]},
                   ensure_ascii=False)
        if first_issue else ""
    )
    first_placeholder = next(
        (r for r in rows if "placeholder" in r["issues"]), None,
    )
    scaffold_params = (
        _scaffold_params_for(first_placeholder["test"], max_chars)
        if first_placeholder else ""
    )

    truncated = bool(units_trunc or tests_trunc or rows_trunc)
    return {
        "success": True,
        "op": "audit",
        "tests_scanned": tests_scanned,
        "ok_count": ok_count,
        "no_assert_count": counts["no_assert"],
        "placeholder_count": counts["placeholder"],
        "trivial_count": counts["trivial"],
        "broad_raises_count": counts["broad_raises"],
        "trustworthy": trustworthy,
        "rows": rows,
        "read_params": read_params,
        "scaffold_params": scaffold_params,
        "truncated": truncated,
        "past_action_summary": (
            f"assertion_audit: trustworthy={str(trustworthy).lower()} "
            f"tests={tests_scanned} issues={tests_scanned - ok_count}"
            + (" (truncated)" if truncated else "")
        ),
    }


def generate_assertion_audit_interface(
    params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("path") or (result or {}).get("path"):
        request_lines.append(f"  Path: {params.get('path') or (result or {}).get('path')}")
    elif params.get("tests_json"):
        request_lines.append("  Input: tests_json")
    elif params.get("source"):
        request_lines.append("  Input: inline source")

    def success_lines(res: dict):
        lines = [
            f"  Tests: {res.get('tests_scanned', 0)}  "
            f"Trustworthy: {'yes' if res.get('trustworthy') else 'no'}  "
            f"Placeholders: {res.get('placeholder_count', 0)}"
        ]
        for row in res.get("rows", [])[:8]:
            mark = "✓" if row.get("verdict") == "ok" else "✗"
            lines.append(
                f"  {mark} {row.get('test', '')} — {row.get('verdict', '')}: "
                f"{row.get('reason', '')}"
            )
        hint = res.get("read_params") or res.get("scaffold_params")
        if hint:
            lines.append(f"  Next: {hint[:200]}")
        if res.get("truncated"):
            lines.append("  (capped: files/tests/rows/chars)")
        return lines

    interface = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"source":"def test_x():\\n    assert True"}.',
    )
    capped, _, _, _ = truncate_lines(
        interface, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
    )
    return capped


class AssertionAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_assertion_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or "audit").strip().lower()
        if op == "clear":
            result = _clear_result()
        elif op == "audit":
            try:
                result = _build_result(params, cfg)
            except Exception as e:
                if params.get("path"):
                    result = path_error_result(e, params.get("path", ""))
                else:
                    result = _fail(str(e))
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
            return f"assertion_audit failed: {result.get('error', 'unknown error')}"
        scanned = result.get("tests_scanned", 0)
        return (
            f"assertion_audit: trustworthy={str(result.get('trustworthy', False)).lower()} "
            f"tests={scanned} issues={scanned - result.get('ok_count', 0)}"
        )
