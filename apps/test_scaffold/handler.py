"""Read-only, deterministic test-skeleton generator.

From a capped code_outline-shaped symbol list (or a single signature) plus a
framework and a set of case kinds, emit bounded inert pytest/unittest test code
with TODO placeholders, a {symbol, case, code} list, a coverage hint and a
ready-to-paste write_to_file params sketch. Nothing is written or executed —
generated code is inert text. Only core.app.app_manager.AppHandler and
apps._lib.* are imported; no cross-app imports, no I/O, no core edits.
"""
from __future__ import annotations

import json
import keyword
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "test_scaffold"
_CASE_KINDS = ("happy", "none_empty", "boundary", "raises")
_MAX_SYMBOLS = 20
_MAX_CASES = 80
_MAX_CHARS = 2000
_MAX_TEST_CODE_CHARS = 12_000
_MAX_ARGS = 8
_INTERFACE_MAX_LINES = 48
_INTERFACE_MAX_CHARS = 4_000

_EMPTY_HINT = (
    'Not executed yet. Execute with {"code_json": '
    '"[{\\"name\\":\\"normalize\\",\\"signature\\":\\"def normalize(s)\\",'
    '\\"params\\":[\\"s\\"]}]", "framework": "pytest"}.'
)


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _str_list(value) -> list[str]:
    """Case-preserving list of stripped, deduped strings (case kinds must not fold case).

    Local stand-in until gate lands ``apps._lib.params.str_list`` (issue #131).
    Keeps this app's existing dict-key handling; the shared helper must support it.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw = list(value)
    elif isinstance(value, str):
        raw = value.replace("\n", ",").split(",")
    elif isinstance(value, dict):
        raw = list(value.keys())
    else:
        raw = [value]
    out: list[str] = []
    for item in raw:
        s = str(item).strip()
        if s and s not in out:
            out.append(s)
    return out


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


def _clean(value, max_chars: int) -> str:
    out, _, _ = truncate_text(str(value), max_chars=max_chars, marker="")
    return out


def _ident(name: str) -> str:
    """Safe identifier fragment for a test function name."""
    s = re.sub(r"\W+", "_", str(name).strip().lower()).strip("_")
    if not s or s[0].isdigit():
        s = "v" + s
    return s


def _class_name(name: str) -> str:
    parts = [p for p in re.split(r"\W+", str(name).strip()) if p]
    return "Test" + "".join(p[:1].upper() + p[1:] for p in parts) or "TestScaffold"


def _fail(error: str) -> dict:
    return {
        "success": False, "error": error, "op": "scaffold", "framework": "",
        "symbol_count": 0, "case_count": 0, "cases": [], "test_code": "",
        "coverage_hint": "", "write_params": "", "truncated": False,
        "past_action_summary": f"test_scaffold failed: {error}",
    }


def _parse_symbols(params: dict) -> tuple[list[dict], Optional[str]]:
    """Return (symbols, error). Accepts code_json list or a single symbol+signature."""
    code_json = params.get("code_json")
    if code_json is not None and str(code_json).strip():
        try:
            parsed = json.loads(str(code_json))
        except Exception as e:
            return [], f"code_json is not valid JSON: {e}"
        if not isinstance(parsed, list):
            return [], "code_json must be a JSON list of symbols"
        symbols: list[dict] = []
        for item in parsed:
            if not isinstance(item, dict):
                return [], "each code_json symbol must be an object"
            if not str(item.get("name") or "").strip():
                return [], "each code_json symbol must have a non-empty name"
            symbols.append(item)
        return symbols, None

    sym_name = str(params.get("symbol") or "").strip()
    if not sym_name:
        return [], "provide code_json or a non-empty symbol"
    return [{"name": sym_name, "signature": str(params.get("signature") or "")}], None


def _args_from_symbol(sym: dict) -> list[str]:
    """Derive argument names from params, else from the signature parentheses."""
    params = sym.get("params")
    if isinstance(params, dict):
        params = list(params.keys())
    if isinstance(params, (list, tuple)):
        names = [str(p).strip() for p in params if str(p).strip()]
        if names:
            return names[:_MAX_ARGS]
    sig = str(sym.get("signature") or "")
    m = re.search(r"\(([^)]*)\)", sig)
    names: list[str] = []
    if m:
        for tok in re.findall(r"\b[a-z_]\w*\b", m.group(1)):
            if tok in ("self", "cls") or keyword.iskeyword(tok):
                continue
            if tok not in names:
                names.append(tok)
    if not names:
        names = ["value"]
    return names[:_MAX_ARGS]


def _args_for_case(case: str, args: list[str]) -> list[str]:
    if case == "none_empty":
        return ["None" if i % 2 == 0 else '""' for i in range(len(args))]
    if case == "boundary":
        cycle = ["0", "1", "[]", '""']
        return [cycle[i % len(cycle)] for i in range(len(args))]
    return list(args)


def _case_code(symbol_name: str, sym_ident: str, case: str,
               framework: str, args: list[str]) -> str:
    call = f"{symbol_name}({', '.join(args)})"
    if framework == "unittest":
        fn = f"def test_{sym_ident}_{case}(self):"
        if case == "raises":
            body = [
                "    with self.assertRaises(Exception):  # TODO: expected exception type",
                f"        {call}",
            ]
        else:
            note = {
                "happy": f"TODO: arrange inputs for {symbol_name}",
                "none_empty": f"TODO: arrange None/empty inputs for {symbol_name}",
                "boundary": "TODO: arrange boundary inputs (0/1/[]/'') for " + symbol_name,
            }[case]
            body = [
                f"    # {note}",
                f"    result = {call}",
                "    self.assertEqual(result, TODO)  # TODO: expected",
            ]
    else:
        fn = f"def test_{sym_ident}_{case}():"
        if case == "raises":
            body = [
                "    with pytest.raises(Exception):  # TODO: expected exception type",
                f"        {call}",
            ]
        else:
            note = {
                "happy": f"TODO: arrange inputs for {symbol_name}",
                "none_empty": f"TODO: arrange None/empty inputs for {symbol_name}",
                "boundary": "TODO: arrange boundary inputs (0/1/[]/'') for " + symbol_name,
            }[case]
            body = [
                f"    # {note}",
                f"    result = {call}",
                "    assert result == TODO  # TODO: expected",
            ]
    return "\n".join([fn] + body)


def _wrap_unittest(cls_name: str, snippets: list[str]) -> str:
    lines = [f"class {cls_name}(unittest.TestCase):"]
    for snip in snippets:
        for line in snip.splitlines():
            lines.append("    " + line if line.strip() else "")
    return "\n".join(lines)


def execute_test_scaffold(params: dict, cfg: dict,
                          handler: Optional[AppHandler] = None) -> dict:
    max_symbols = _coerce_int(params.get("max_symbols", cfg.get("max_symbols", 10)), 10, 1, _MAX_SYMBOLS)
    max_cases = _coerce_int(params.get("max_cases", cfg.get("max_cases", 40)), 40, 1, _MAX_CASES)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 800)), 800, 1, _MAX_CHARS)

    op = str(params.get("op") or "scaffold").strip().lower()
    if op == "clear":
        return {
            "success": True, "op": "clear", "framework": "", "symbol_count": 0,
            "case_count": 0, "cases": [], "test_code": "", "coverage_hint": "",
            "write_params": "", "truncated": False,
            "past_action_summary": "test_scaffold: cleared",
        }
    if op != "scaffold":
        return _fail(f"unknown op: {op} (want scaffold|clear)")

    framework = str(params.get("framework", cfg.get("framework", "pytest")) or "pytest").strip().lower()
    if framework not in ("pytest", "unittest"):
        return _fail("framework must be pytest or unittest")

    raw_cases = params.get("cases")
    case_kinds = list(_CASE_KINDS) if raw_cases is None else _str_list(raw_cases)
    if not case_kinds:
        case_kinds = list(_CASE_KINDS)
    bad_case = next((k for k in case_kinds if k not in _CASE_KINDS), None)
    if bad_case is not None:
        return _fail(f"unknown case kind: {bad_case} (want happy|none_empty|boundary|raises)")

    symbols, error = _parse_symbols(params)
    if error is not None:
        return _fail(error)

    truncated = False
    if len(symbols) > max_symbols:
        symbols = symbols[:max_symbols]
        truncated = True

    base_cls = str(params.get("class_name") or "").strip()
    case_rows: list[dict] = []
    emitted_kinds: list[str] = []
    code_blocks: list[str] = []
    for sym in symbols:
        name = str(sym["name"]).strip()
        sym_ident = _ident(name)
        args = _args_from_symbol(sym)
        cls_name = base_cls if (base_cls and len(symbols) == 1) else _class_name(name)
        snippets: list[str] = []
        for case in case_kinds:
            if len(case_rows) >= max_cases:
                truncated = True
                break
            code = _case_code(name, sym_ident, case, framework, _args_for_case(case, args))
            code, ctrunc, _ = truncate_text(code, max_chars=max_chars, marker="")
            if ctrunc:
                truncated = True
            case_rows.append({"symbol": name, "case": case, "code": code})
            if case not in emitted_kinds:
                emitted_kinds.append(case)
            snippets.append(code)
        if not snippets:
            continue
        if framework == "unittest":
            code_blocks.append(_wrap_unittest(cls_name, snippets))
        else:
            code_blocks.append("\n\n".join(snippets))

    test_code = "\n\n".join(code_blocks)
    test_code, aggr_trunc, _ = truncate_text(
        test_code, max_chars=_MAX_TEST_CODE_CHARS, marker="\n... [test_code truncated]"
    )
    if aggr_trunc:
        truncated = True

    skipped = [k for k in case_kinds if k not in emitted_kinds]
    coverage_hint = (
        f"emitted: {', '.join(emitted_kinds) or 'none'}; "
        f"requested: {', '.join(case_kinds)}; "
        f"skipped: {', '.join(skipped) if skipped else 'none'}"
    )
    module = _ident(symbols[0]["name"]) if symbols else "scaffold"
    write_params = json.dumps(
        {"path": f"tests/test_{module}.py", "content": test_code}, ensure_ascii=False
    )

    return {
        "success": True,
        "op": "scaffold",
        "framework": framework,
        "symbol_count": len(symbols),
        "case_count": len(case_rows),
        "cases": case_rows,
        "test_code": test_code,
        "coverage_hint": coverage_hint,
        "write_params": write_params,
        "truncated": truncated,
        "past_action_summary": (
            f"test_scaffold: symbols={len(symbols)} cases={len(case_rows)} fw={framework}"
            + (" (truncated)" if truncated else "")
        ),
    }


def generate_test_scaffold_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    # An explicit scaffold_state param wins so a human can seed/transplant state.
    explicit = params.get("scaffold_state")
    if isinstance(explicit, dict):
        result = explicit
    elif result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("symbol"):
        request_lines.append(f"  Symbol: {params.get('symbol')}")
    if params.get("code_json"):
        request_lines.append("  code_json: (provided)")
    request_lines.append(f"  Framework: {params.get('framework', 'pytest')}")

    def success_lines(res: dict):
        lines = [
            f"  Symbols: {res.get('symbol_count', 0)}  Cases: {res.get('case_count', 0)}  "
            f"Framework: {res.get('framework', '')}"
        ]
        if res.get("truncated"):
            lines.append("  (capped: symbols/cases/chars)")
        rows = []
        for i, c in enumerate(res.get("cases", []), 1):
            code = str(c.get("code", ""))
            one = code.splitlines()[0] if code.splitlines() else ""
            rows.append(f"{i}. {c.get('symbol', '')}/{c.get('case', '')} — {one}")
        lines.append("")
        if not rows:
            lines.append("  (no cases)")
        else:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
            )
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        if res.get("coverage_hint"):
            lines.append("")
            lines.append(f"  Coverage: {res['coverage_hint']}")
        if res.get("write_params"):
            lines.append(f"  Write: {_clean(res['write_params'], 200)}")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class TestScaffoldHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_test_scaffold_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_test_scaffold(params, cfg, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"scaffold_state": stored, "agent_id": params.get("agent_id", "")},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"test_scaffold failed: {result.get('error', 'unknown error')}"
        return (
            f"test_scaffold: symbols={result.get('symbol_count', 0)} "
            f"cases={result.get('case_count', 0)} fw={result.get('framework', '')}"
        )
