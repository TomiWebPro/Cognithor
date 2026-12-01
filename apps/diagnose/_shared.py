from __future__ import annotations
from __future__ import annotations
"""Shared internals (split from handler.py, issue #349)."""
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

__all__ = [
    "R",
    "_APP_ID",
    "_CATEGORY_REASON",
    "_CATEGORY_TABLE",
    "_CAUSE_MAP",
    "_CAUSE_ORDER",
    "_CAUSE_SIGNALS",
    "_DEF_CHARS",
    "_DEF_ROWS",
    "_DEF_TOPK",
    "_DISCRIM",
    "_EMPTY_HINT",
    "_EXC_SUFFIXES",
    "_HINT_CAP",
    "_INPUT_CAP",
    "_INTERFACE_LINES",
    "_KIND_EXC",
    "_MODES",
    "_PASSING",
    "_SANDBOX_EXC",
    "_SEQ_NAMES",
    "_STATE",
    "_STATE_CAP",
    "_STATE_KEY",
    "_STOPWORDS",
    "_acquire_source",
    "_analyze_ast",
    "_as_dict",
    "_as_list",
    "_bool",
    "_cap",
    "_cap_ex",
    "_categorize",
    "_config",
    "_decode_tb",
    "_emit_code",
    "_empty_state",
    "_evidence",
    "_EXPLAIN_TOTAL_SOURCE_BUDGET",
    "_fail",
    "_float",
    "_frame_source",
    "_infer_stubs",
    "_int",
    "_literal_ok",
    "_message_literals",
    "_normalize_failures",
    "_normalize_sig",
    "_opts",
    "_paste",
    "_read_text",
    "_read_text_source",
    "_rx",
    "_state_string",
    "_tab_state",
    "dice",
    "dice_shared",
    "jaccard",
    "text_shingles",
]
_APP_ID = "diagnose"
_MODES = ("report", "explain", "repro", "cluster", "causes", "blame")
_STATE_KEY, _HINT_CAP, _STATE_CAP, _INPUT_CAP = "diagnose_state", 1200, 6000, 200
_DEF_ROWS, _DEF_CHARS, _DEF_TOPK = 30, 240, 5
_INTERFACE_LINES = 50
_STATE = {}
_EMPTY_HINT = ('Not executed yet. Run execute with {"mode":"report","text":"..."}. '
               'Modes: report|explain|repro|cluster|causes|blame.')
# ---- folded regex/table constants (stdlib re) ----
_rx = {
    "passed_n": r"\b(\d+)\s+passed\b", "failed_n": r"\b(\d+)\s+failed\b",
    "errors_n": r"\b(\d+)\s+errors?\b", "skipped_n": r"\b(\d+)\s+skipped\b",
    "ran_n": r"\bRan\s+(\d+)\s+test",
    "fail_sum": r"\bFAILED\s*\(\s*failures\s*=\s*(\d+)(?:\s*,\s*errors\s*=\s*(\d+))?",
    "py_failed": r"^\s*FAILED\s+(.+?)(?:\s+-\s+(.*))?$",
    "py_error": r"^\s*ERROR\s+(.+?)(?:\s+-\s+(.*))?$",
    "py_passed": r"^\s*PASSED\s+(.+)$", "fail_colon": r"^\s*FAIL:\s*(.+)$",
    "go_fail": r"^\s*---\s+FAIL:\s*(.+)$", "go_pass": r"^\s*---\s+PASS:\s*(.+)$",
    "go_ok": r"^\s*ok\s+\S+(?:\s+.*)?$", "skipped": r"^\s*SKIPPED\s*(?:\S.*)?$",
    "generic_fail": r"^\s*(?:FAIL|ERROR)\b", "generic_pass": r"^\s*(?:PASS|OK)\b",
    "decoration": r"^\s*[=]{3,}", "fail_paren": r"^\s*FAILED\s*\(",
    "frame": r'^\s*File\s+"([^"]+)",\s+line\s+(\d+),\s+in\s+(.+?)\s*$',
    "quoted": r"'([^']*)'|\"([^\"]*)\"", "number": r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.])",
    "bool": r"\b(True|False|true|false)\b", "none": r"\b(None|null)\b",
    "path": r"[A-Za-z]:\\(?:[^\s\\]+\\)*[^\s\\]+|(?:/[\w.\-@+]+)+",
    "hex": r"0x[0-9a-fA-F]+",
    "uuid": r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
    "time": r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?",
    "line": r":\d+(?::\d+)?|\bline\s+\d+\b", "num": r"\b\d+(?:\.\d+)?\b",
    "token": r"[a-z]+", "line_num": r"(?:line|:)\s*(\d+)",
}
R = {k: re.compile(v, re.I if k in ("ran_n", "fail_sum", "skipped", "generic_fail",
                                    "generic_pass", "line", "line_num") else 0) for k, v in _rx.items()}
_EXC_SUFFIXES = "Error|Exception|Warning|Interrupt|Exit|Failure"
R["exc"] = re.compile(r"^\s*(?:E\s{3})?([A-Za-z_][A-Za-z0-9_.]*(?:" + _EXC_SUFFIXES + r"))\s*:\s*(.*)$")
R["exc_bare"] = re.compile(r"^\s*(?:E\s{3})?([A-Za-z_][A-Za-z0-9_.]*(?:" + _EXC_SUFFIXES + r"))\s*$")
_SEQ_NAMES = frozenset("items item lst list arr array seq sequence data values value xs ys rows elements collection buf content s l a b".split())
_SANDBOX_EXC = frozenset("ValueError TypeError KeyError IndexError ZeroDivisionError NameError RuntimeError StopIteration AssertionError ImportError OverflowError AttributeError ArithmeticError LookupError OSError Warning Exception BaseException".split())
_PASSING = frozenset("pass passed ok success green greenish".split())
_STOPWORDS = frozenset("the a an and or of in on to for is are was were be been by with at as it its that this from than then has have had did does do not no but if so into about over under after before between up down out off again more most can could would should will shall may might must".split())
_CATEGORY_TABLE = (
    (("module not found", "importerror", "no module named"), "import"),
    (("attributeerror", "has no attribute"), "attribute"), (("typeerror",), "type"),
    (("assertionerror", "expected ", " got "), "assertion"),
    (("timeout", "timed out", "deadline"), "timeout"),
    (("filenotfound", "no such file"), "io"), (("permission denied", "eacces"), "permission"),
    (("dependency", "version conflict"), "dependency"),
    (("syntaxerror", "indentationerror"), "syntax"),
    (("keyerror", "indexerror", "valueerror"), "data"))
_CATEGORY_REASON = {
    "import": "missing or unimportable module", "attribute": "missing object attribute",
    "type": "wrong argument/operand type", "assertion": "asserted expectation not met",
    "timeout": "operation exceeded its deadline", "io": "file or resource not found",
    "permission": "access denied by permissions", "dependency": "dependency or version conflict",
    "syntax": "source syntax/indentation error", "data": "bad key/index/value data",
    "other": "unclassified error signature"}
_KIND_EXC = {"import": "ModuleNotFoundError", "attribute": "AttributeError", "type": "TypeError",
             "assertion": "AssertionError", "timeout": "TimeoutError", "io": "FileNotFoundError",
             "permission": "PermissionError", "dependency": "ImportError", "syntax": "SyntaxError",
             "data": "ValueError", "other": "Exception"}
_CAUSE_SIGNALS = (
    ("import", ("importerror", "modulenotfound", "no module named", "cannot import")),
    ("attribute_none", ("nonetype", "has no attribute", "attributeerror", "none")),
    ("type", ("typeerror", "not callable", "takes ", "argument", "unpack")),
    ("assertion_logic", ("assertionerror", "assert", "expected ", " got ", "off-by-one")),
    ("timeout_performance", ("timeout", "timed out", "slow", "deadlock", "took ")),
    ("io_permission", ("filenotfound", "permissionerror", "enoent", "eacces", "is a directory", "no such file")),
    ("dependency_version", ("incompatible", "version", "requires", "conflicting dependency", "pkg_resources")),
    ("syntax", ("syntaxerror", "indentationerror", "unexpected token", "invalid syntax")),
    ("data_schema", ("keyerror", "schema", "missing field", "invalid json", "type mismatch")),
    ("concurrency", ("race", "flaky", "intermittent", "thread", "concurrent")))
_CAUSE_ORDER = tuple(c for c, _ in _CAUSE_SIGNALS)
_CAUSE_MAP = {"import": "import", "attribute": "attribute_none", "type": "type",
              "assertion": "assertion_logic", "timeout": "timeout_performance",
              "io": "io_permission", "permission": "io_permission",
              "dependency": "dependency_version", "syntax": "syntax", "data": "data_schema"}
_DISCRIM = {("import", "dependency_version"): "print the resolved module path/version in the failing environment",
            ("attribute_none", "type"): "assert the value is not None immediately before the offending line",
            ("type", "assertion_logic"): "re-run call_site_audit on the changed function signature",
            ("io_permission", "data_schema"): "print the exact path and parsed payload keys at the failure point",
            ("timeout_performance", "concurrency"): "re-run single-worker and log the elapsed time per step"}
# ------------------------------ helpers ------------------------------

def _int(v, d, lo, hi):
    try: n = int(v)
    except (TypeError, ValueError): n = int(d)
    return max(lo, min(hi, n))
#201: local stand-in for gate-owned apps/_lib/params.py::coerce_float (NaN/±inf guard + clamp).
def _float(v, d, lo, hi):
    try: f = float(v)
    except (TypeError, ValueError): f = float(d)
    if f != f or math.isinf(f): f = float(d)
    return max(lo, min(hi, f))
def _bool(v, d=False):
    if v is None:
        return d
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
            return False
    return d
def _cap_ex(v, n):
    if v is None: return "", False
    out, tr, _ = truncate_text(" ".join(str(v).split()), max_chars=n, marker="")
    return out, bool(tr)
def _cap(v, n): return _cap_ex(v, n)[0]
def _as_list(raw, label):
    if raw is None or raw == "":
        return [], ""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None, f"{label} must be a valid JSON array"
    return (raw, "") if isinstance(raw, list) else (None, f"{label} must be a JSON array")
def _as_dict(raw):
    if isinstance(raw, dict): return dict(raw)
    if isinstance(raw, str):
        try:
            loaded = json.loads(raw)
            return dict(loaded) if isinstance(loaded, dict) else {}
        except (ValueError, TypeError): pass
    return {}
def _opts(p): return _as_dict(p.get("opts_json"))
def _evidence(p): return _as_dict(p.get("evidence_json"))
def _paste(obj): return truncate_text(json.dumps(obj, ensure_ascii=False), max_chars=_HINT_CAP, marker="")[0]
def _state_string(state):
    try: out = json.dumps(state, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError): out = "{}"
    return truncate_text(out, max_chars=_STATE_CAP, marker="")[0]
def _empty_state():
    return {"has_executed": False, "last_mode": "", "last_op": "run", "last_error": "",
            "truncated": False, "sessions": {}, "last": {}}
def _config(p, handler=None):
    cfg = p.get("_app_config")
    if isinstance(cfg, dict): return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(p.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict): return loaded
        except Exception: pass
    return {}
def _tab_state(ctx, agent_id, tab_label):
    """Read this app's own tab state back through the injected context (read-only)."""
    if not agent_id:
        return {}
    # Issue #196: read own tab state via the sanctioned context accessor
    # (AppHandlerContext.list_open_tabs) instead of private _svc raw SQL.
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        rows = []
    for row in (rows or []):
        try:
            app_id, label, raw = str(row.get("app_id") or ""), str(row.get("tab_label") or ""), row.get("params")
            p = json.loads(raw) if raw else {}
        except Exception:
            continue
        found = p.get(_STATE_KEY) if isinstance(p, dict) else None
        if app_id == _APP_ID and (not tab_label or not label or label == tab_label) and isinstance(found, dict) and found:
            return found
    return {}
def _fail(mode, err):
    return {"success": False, "mode": mode, "error": err, "truncated": False,
            "past_action_summary": f"diagnose {mode} failed: {err}"}
def _read_text_source(
    params: dict,
    cfg: dict,
    *,
    text_cap: int,
    byte_cap: int | None = None,
    label: str = "file",
    no_input_error: str | None = None,
    join_working_dir: bool = False,
    trim_path: bool = True,
    strip_nul: bool = False,
    error_with_path: bool = False,
):
    """Inline-text-or-guarded-file source loader (issue #120).

    Local stand-in for the shared helper requested in
    ``proposals/_lib-requests.md``; builders may not edit ``apps/_lib/``.
    Returns ``(text, source, truncated, error)`` and never raises for a bad
    input, so each caller keeps its own error policy and result shape:

    * ``text_cap`` — ``truncate_text`` cap for inline text and decoded bytes.
    * ``byte_cap`` — bytes read (cap+1) before truncation; defaults to ``text_cap``.
    * ``label`` — noun used in the binary-file error message.
    * ``no_input_error`` — exact error text when neither text nor path is given.
    * ``join_working_dir`` — resolve relative paths under ``working_dir`` when true.
    * ``trim_path`` — strip surrounding whitespace from the path before resolving.
    * ``strip_nul`` — drop NUL bytes beyond the sniff window after decoding.
    * ``error_with_path`` — return ``(error, raw_path)`` instead of a bare error.
    """
    if byte_cap is None:
        byte_cap = text_cap
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=text_cap)
        return capped, "text", trunc, None
    raw = str(params.get("path") or "").strip() if trim_path else params.get("path", "")
    if not raw or not str(raw).strip():
        return "", "", False, ValueError(
            no_input_error or f"no input: pass text or a path-guarded {label}"
        )
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    candidate = raw if os.path.isabs(raw) else (os.path.join(wd, raw) if join_working_dir else raw)
    try:
        resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
        with open(resolved, "rb") as fh:
            data = fh.read(byte_cap + 1)
        file_trunc = len(data) > byte_cap
        if b"\0" in data[:8192]:
            raise ValueError(f"{label} appears to be binary (NUL byte found)")
        content = data[:byte_cap].decode("utf-8", errors="replace")
        if strip_nul:
            content = content.replace("\0", "")
        capped, text_trunc, _ = truncate_text(content, max_chars=text_cap)
        return capped, "path", (file_trunc or text_trunc), None
    except Exception as e:
        return "", "path", False, (e, raw) if error_with_path else e


def _read_text(p, cfg, n):
    text, _, tr, error = _read_text_source(
        p,
        cfg,
        text_cap=n,
        byte_cap=n * 2,
        label="log file",
        no_input_error="no input: pass text or a path-guarded path",
        trim_path=False,
    )
    if error is not None:
        raise error
    return text, bool(tr)
_EXPLAIN_TOTAL_SOURCE_BUDGET = 256 * 1024


def _frame_source(fr, wd, cfg, max_lines, budget=None):
    raw = fr.get("file", "")
    candidate = raw if os.path.isabs(raw) else os.path.join(wd or ".", raw)
    try:
        resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
        # Output snippet is capped at max(200, max_lines*200) chars; read at
        # most ~4x that plus headroom for the NUL check and line windowing.
        cap = max(200, max_lines * 200)
        allowance = min(cap * 4 + 8192, budget) if budget is not None else cap * 4 + 8192
        if allowance <= 0:
            fr.update({"source": "", "resolved": resolved,
                       "skipped": "source too large (per-call source budget exhausted)"})
            return True, 0
        with open(resolved, "rb") as fh:
            data = fh.read(allowance + 1)
        overflow = len(data) > allowance
        if overflow:
            data = data[:allowance]
        if b"\0" in data[:8192]:
            raise ValueError("binary file")
        lines = data.decode("utf-8", "replace").splitlines()
        ln = int(fr.get("line", 1))
        half = max_lines // 2
        lo, hi = max(0, ln - 1 - half), min(len(lines), ln + half)
        if lo >= hi:
            raise ValueError("line out of range")
        snippet = "\n".join(f"{i + 1}: {lines[i]}" for i in range(lo, hi))
        snippet, tr, _ = truncate_text(snippet, max_chars=max(200, max_lines * 200))
        fr.update({"source": snippet, "resolved": resolved, "skipped": ""})
        return bool(tr or overflow), len(data)
    except Exception as e:
        fr.update({"source": "", "skipped": f"path not readable: {type(e).__name__}"})
        return False, 0
def _decode_tb(p):
    raw = p.get("traceback_json")
    if raw not in (None, ""):
        if isinstance(raw, (dict, list)):
            data = raw
        elif isinstance(raw, str):
            try:
                data = json.loads(raw)
            except (ValueError, TypeError) as e:
                raise ValueError(f"invalid traceback_json: {e}")
        else:
            raise ValueError("traceback_json must be a JSON string or object")
        if not isinstance(data, dict):
            raise ValueError("traceback_json must decode to an object")
        exc = str(data.get("exception_type") or data.get("type") or "").strip()
        msg = str(data.get("message") or data.get("exception_message") or "").strip()
        raw_frames, tb_focus = data.get("frames"), data.get("focus_index", -1)
    else:
        exc = str(p.get("exception_type") or "").strip()
        msg = str(p.get("message") or "").strip()
        raw_frames, tb_focus = None, p.get("focus_index", -1)
    if not exc:
        raise ValueError("no exception_type supplied (pass exception_type or traceback_json)")
    if p.get("focus_index") is not None:
        tb_focus = p.get("focus_index")
    if raw_frames is None or raw_frames == []:
        line = _int(p.get("line", 0), 0, 0, 100000)
        if not 1 <= line <= 100000:
            line = 1
        return exc, msg, [], line, ""
    if not isinstance(raw_frames, list) or not raw_frames:
        raise ValueError("frames must be a non-empty list")
    frames = []
    for fr in raw_frames:
        if not isinstance(fr, dict):
            raise ValueError("each frame must be an object")
        try:
            line = int(fr.get("line"))
        except (TypeError, ValueError):
            raise ValueError("each frame needs an integer line")
        if not 1 <= line <= 100000:
            raise ValueError("frame line out of range (1-100000)")
        frames.append({"file": str(fr.get("file") or fr.get("path") or "").strip(), "line": line,
                       "func": str(fr.get("func") or fr.get("function") or "").strip(),
                       "source_line": str(fr.get("source_line") or fr.get("source") or "").strip()})
        if len(frames) >= 30:
            break
    idx = _int(tb_focus, -1, -1, len(frames) - 1)
    if idx < 0:
        idx = len(frames) - 1
    return exc, msg, frames, frames[idx]["line"], frames[idx]["file"]
def _acquire_source(p, cfg, focus_line, max_lines):
    inline = p.get("source")
    if isinstance(inline, str) and inline.strip():
        src, tr, _ = truncate_text(inline, max_chars=max(8000, max_lines * 300))
        focus_line = max(1, min(focus_line, max(1, len(src.splitlines()))))
        return src, 1, "", str(p.get("path") or ""), bool(tr), focus_line
    raw = p.get("path", "")
    if not raw or not str(raw).strip():
        raise ValueError("no source: pass inline 'source' or a path-guarded 'path'")
    resolved = resolve_fs_path(raw, app_config=cfg, expect="file", must_exist=True)
    with open(resolved, "rb") as fh:
        data = fh.read(1024 * 1024 + 1)
    if b"\0" in data[:8192]:
        raise ValueError("source file appears to be binary (NUL byte found)")
    all_lines = data.decode("utf-8", "replace").splitlines()
    half = max_lines // 2
    lo, hi = max(0, focus_line - 1 - half), min(len(all_lines), focus_line + half)
    window = "\n".join(f"{i + 1}: {all_lines[i]}" for i in range(lo, hi))
    src, src_tr, _ = truncate_text(window, max_chars=max(8000, max_lines * 300))
    return (src, lo + 1, resolved, str(raw),
            bool(len(data) > 1024 * 1024 or src_tr or lo > 0 or hi < len(all_lines)), focus_line)
def _literal_ok(v):
    if v is None or isinstance(v, (bool, int, str)): return True
    if isinstance(v, float): return v == v and abs(v) != float("inf")
    if isinstance(v, (list, tuple)): return all(_literal_ok(x) for x in v)
    if isinstance(v, dict): return all(isinstance(k, str) and _literal_ok(x) for k, x in v.items())
    return False
def _analyze_ast(source, start, focus_line):
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        raise ValueError(f"syntax error in source: {e.msg} (line {e.lineno})")
    lines = source.splitlines()
    rel = focus_line - start + 1
    failing = lines[rel - 1].strip() if 0 <= rel - 1 < len(lines) else ""
    span = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.lineno <= rel <= (n.end_lineno or n.lineno)]
    node = max(span, key=lambda n: (n.lineno, -(n.end_lineno or n.lineno))) if span else None
    if node is None:
        return {"function": "<module>", "signature": "", "arg_names": [], "defaults": {},
                "func_src": textwrap.dedent(source), "failing_line": failing, "is_module": True}
    args = node.args
    pos = list(getattr(args, "posonlyargs", [])) + list(args.args)
    kw = list(args.kwonlyargs)
    names = [a.arg for a in pos + kw]
    defaults = {}
    for seq, defs in ((pos, [None] * (len(pos) - len(args.defaults)) + list(args.defaults)), (kw, list(args.kw_defaults))):
        for arg, default in zip(seq, defs):
            if default is not None:
                try:
                    val = ast.literal_eval(default)
                    if _literal_ok(val):
                        defaults[arg.arg] = val
                except Exception:
                    pass
    parts = [f"{nm}={defaults[nm]!r}" if nm in defaults else nm for nm in names]
    lo, hi = max(1, node.lineno), max(max(1, node.lineno), node.end_lineno or 1)
    return {"function": node.name, "signature": f"def {node.name}({', '.join(parts)})",
            "arg_names": names, "defaults": defaults,
            "func_src": textwrap.dedent("\n".join(lines[lo - 1:hi])),
            "failing_line": failing, "is_module": False}
def _message_literals(msg):
    found = []
    for m in R["quoted"].finditer(msg):
        found.append(m.group(1) if m.group(1) is not None else m.group(2))
    for m in R["number"].finditer(msg):
        try:
            found.append(float(m.group(0)) if "." in m.group(0) else int(m.group(0)))
        except ValueError:
            pass
    for m in R["bool"].finditer(msg):
        found.append(m.group(1).lower() == "true")
    for m in R["none"].finditer(msg):
        found.append(None)
    return found
def _infer_stubs(exc, msg, failing, info, max_stubs, n):
    stubs, needs, hints, truncated = {}, [], [], False
    names, literals = info["arg_names"], _message_literals(msg)
    for nm in names:
        if nm in info["defaults"] and len(stubs) < max_stubs:
            stubs[nm] = info["defaults"][nm]
        if nm in stubs or len(stubs) >= max_stubs:
            continue
        low = nm.lower()
        if exc == "IndexError" and low in _SEQ_NAMES:
            stubs[nm] = []
            hints.append(f"stub {nm}=[] (empty sequence reproduces out-of-range index)")
        elif exc == "ZeroDivisionError" and ("div" in low or "den" in low or low == "b"):
            stubs[nm] = 0
            hints.append(f"stub {nm}=0 reproduces division by zero")
        elif exc == "KeyError" and any(k in low for k in ("dict", "data", "map", "d", "obj")):
            stubs[nm] = {}
            hints.append(f"stub {nm}={{}} reproduces missing key")
        if literals and nm not in stubs and len(stubs) < max_stubs:
            stubs[nm] = literals.pop(0)
    if failing and len(names) == 1 and names[0] not in stubs:
        try:
            expr = ast.parse(failing.lstrip(), mode="eval")
            consts = [x.value for x in ast.walk(expr) if isinstance(x, ast.Constant) and _literal_ok(x.value)]
            if len(consts) == 1:
                stubs[names[0]] = consts[0]
                hints.append(f"stub {names[0]}={consts[0]!r} from failing statement literal")
        except SyntaxError:
            pass
    for nm in names:
        if nm not in stubs:
            if len(needs) >= max_stubs:
                truncated = True
                break
            needs.append({"name": nm, "reason": "no literal default or message/statement stub inferred",
                          "value_hint": f"provide a concrete value for {nm}"})
    named = [nm for nm in names if nm in failing]
    if len(named) > 1:
        hints.append(f"failing line uses {', '.join(named)} — stub unrelated locals")
    if failing and len(failing) > n // 2:
        truncated = True
        hints.append("long failing statement — drop surrounding lines")
    if len(stubs) + len(needs) > max_stubs or any(len(str(h)) > n for h in hints):
        truncated = True
    return stubs, needs, hints[:max_stubs], truncated
def _emit_code(info, stubs, exc, style, n):
    safe = exc if exc in _SANDBOX_EXC else "Exception"
    assigns = "\n".join(f"{nm} = {stubs[nm]!r}" if nm in stubs else f"{nm} = TODO: {nm}" for nm in info["arg_names"])
    src, entry = info["func_src"].strip("\n"), info["function"]
    if style == "pytest":
        if info["is_module"]:
            preamble, body = "", textwrap.indent(src or "pass", "    ")
        else:
            call = f"{entry}({', '.join(info['arg_names'])})"
            preamble = (src + "\n\n") if src else ""
            body = textwrap.indent(assigns + "\n" + f"with pytest.raises({safe}):\n    {call}", "    ")
        code = "import pytest\n\n" + preamble + f"def test_repro_{re.sub(r'\W', '_', entry)}():\n" + body
    else:
        block = (src or "pass") if info["is_module"] else ((src + "\n\n") if src else "") + assigns + "\n" + f"{entry}({', '.join(info['arg_names'])})"
        code = f"try:\n{textwrap.indent(block, '    ')}\nexcept {safe} as e:\n    print({safe + ': '!r}, e)"
    capped, tr, _ = truncate_text(code, max_chars=n)
    return capped, bool(tr)
def _categorize(text):
    low = " " + " ".join(str(text).lower().split()) + " "
    for needles, kind in _CATEGORY_TABLE:
        if any(x in low for x in needles): return kind
    return "other"
def _normalize_sig(text):
    s = str(text)
    for pat, repl in ((R["path"], " pathref "), (R["hex"], " hexref "), (R["uuid"], " uuidref "),
                      (R["time"], " timeref "), (R["line"], " "), (R["num"], " ")): s = pat.sub(repl, s)
    tokens = [t for t in R["token"].findall(s.lower()) if len(t) > 1 and t not in _STOPWORDS]
    return " ".join(tokens), frozenset(tokens)
def _normalize_failures(raw, rows, n, failed_only):
    data, err = _as_list(raw, "failures_json")
    if err:
        return None, err, False
    if not data:
        return None, "failures_json must contain at least one failure", False
    truncated = len(data) > rows or len(data) > _INPUT_CAP
    failures = []
    for item in data[:rows]:
        if isinstance(item, str):
            name, status, trace, path, msg = "", "", item, "", item
        elif isinstance(item, dict):
            name = _cap(item.get("name"), 120)
            status = str(item.get("status") or "").strip().lower()
            trace, path = str(item.get("traceback") or ""), _cap(item.get("path"), 200)
            msg = item.get("message") or item.get("reason") or ""
            if not msg and trace:
                kept = [ln.strip() for ln in trace.splitlines() if ln.strip()]
                msg = kept[-1] if kept else ""
        else:
            return None, "each failure must be an object or a string", False
        if failed_only and status in _PASSING:
            continue
        msg, mtr = _cap_ex(msg, n)
        trace, ttr = truncate_text(trace, max_chars=n * 2, marker="")[:2]
        truncated = truncated or mtr or ttr
        if not msg:
            return None, "each failure needs a message, reason or traceback", False
        lm = R["line_num"].search(trace + " " + msg)
        line = max(1, min(100000, int(lm.group(1)))) if lm else 1
        kind = _categorize(msg + " " + trace)
        signature, tokens = _normalize_sig(f"{kind}: {msg}")
        failures.append({"name": name, "message": msg, "traceback": trace, "path": path, "line": line,
                         "kind": kind, "signature": signature, "tokens": sorted(tokens)})
    return failures, "", bool(truncated)
# --- Issue #193: local stand-in for gate-owned apps._lib/similarity.py -------
# Apps may not import each other and gate solely owns apps/_lib/, so this block
# is replicated byte-for-byte in code_scan / diagnose / source_dedup until the
# helper lands (request filed in proposals/_lib-requests.md). Change all three
# together — do not let the scoring policies drift again.
def text_shingles(tokens, n=(2, 3)) -> Counter:
    """Multiset of contiguous token n-grams (2/3-grams by default)."""
    toks = list(tokens)
    out: Counter = Counter()
    for k in n:
        for i in range(len(toks) - k + 1):
            out[tuple(toks[i:i + k])] += 1
    return out
def dice_shared(a: Counter, b: Counter) -> tuple:
    """(score, shared_count); min/max denominator, clamped to [0, 1]."""
    keys = a.keys() | b.keys()
    numer = sum(min(a.get(k, 0), b.get(k, 0)) for k in keys)
    denom = sum(max(a.get(k, 0), b.get(k, 0)) for k in keys)
    return (max(0.0, min(1.0, numer / denom)) if denom else 0.0), numer
def dice(a: Counter, b: Counter) -> float:
    """Clamped multiset Dice with the single #193 policy: both-empty -> 0.0."""
    return dice_shared(a, b)[0]
def jaccard(a, b) -> float:
    """Set Jaccard with the same both-empty -> 0.0 policy."""
    union = a | b
    return len(a & b) / len(union) if union else 0.0
