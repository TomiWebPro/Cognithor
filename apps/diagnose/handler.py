"""Unified failure-diagnosis loop (diagnose SPLIT A fold).
Folds test_report / traceback_explain / bug_repro / failure_cluster plus the
hypothesis_ranker / bisect_hint SPEC sketches into ONE app driven by a `mode`
param: one test-log decoder (report/cluster), one traceback decoder (explain/
repro), one token/score ranker core (causes/blame). State echoes to this app's
own tab under `diagnose_state`; module _STATE is a tab-less fallback. Offline,
stdlib only; no execution and no I/O beyond guarded reads.
"""
from __future__ import annotations
import ast, json, math, os, re, textwrap
from collections import Counter
from typing import Optional
from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler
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
def _tokens(text):
    return {t for t in R["token"].findall(str(text).lower()) if len(t) > 2 and t not in _STOPWORDS}
# ------------------------------ report ------------------------------
def _mode_report(text, rows, n):
    lines = text.splitlines()
    summary = {}
    for key, name in (("passed", "passed_n"), ("failed", "failed_n"),
                      ("errors", "errors_n"), ("skipped", "skipped_n")):
        for ln in lines:
            m = R[name].search(ln)
            if m:
                summary[key] = int(m.group(1))
    for ln in lines:
        m = R["fail_sum"].search(ln)
        if m:
            summary["failed"] = int(m.group(1))
            if m.group(2):
                summary["errors"] = int(m.group(2))
        m = R["ran_n"].search(ln)
        if m and "total" not in summary:
            summary["total"] = int(m.group(1))
    failures, npass, nfail, nerr, nskip = [], 0, 0, 0, 0
    found, cap = bool(summary), False
    for idx, ln in enumerate(lines):
        if R["decoration"].match(ln) or R["fail_paren"].match(ln):
            continue
        name = reason = kind = ""
        m = R["py_failed"].match(ln) or R["py_error"].match(ln)
        if m:
            kind = "errors" if R["py_error"].match(ln) else "failed"
            name, reason = m.group(1).strip(), (m.group(2) or "").strip()
        else:
            m = R["fail_colon"].match(ln) or R["go_fail"].match(ln)
            if m:
                kind, name, reason = "failed", m.group(1).strip(), ""
            elif R["skipped"].match(ln):
                nskip += 1
                found = True
                continue
            elif (R["py_passed"].match(ln) or R["go_pass"].match(ln)
                  or R["go_ok"].match(ln) or R["generic_pass"].match(ln)):
                npass += 1
                found = True
                continue
            elif R["generic_fail"].match(ln):
                kind, name, reason = "failed", ln.strip()[:300], ""
        if not kind:
            continue
        found = True
        if kind == "errors": nerr += 1
        else: nfail += 1
        if len(failures) < rows:
            snips = [x.strip() for x in lines[idx + 1: idx + 7] if x.strip() and x[:1].isspace()][:6]
            failures.append({"name": _cap(name, 300), "reason": _cap(reason, 300),
                             "snippet": truncate_text("\n".join(snips), max_chars=n, marker=" ...[t]")[0]})
        else:
            cap = True
    if not found:
        return _fail("report", "no test result lines found")
    passed, failed = summary.get("passed", npass), summary.get("failed", nfail)
    errors, skipped = summary.get("errors", nerr), summary.get("skipped", nskip)
    ok = failed == 0 and errors == 0
    verdict = f"passed={passed} failed={failed} errors={errors} skipped={skipped} ok={ok}"
    return {"success": True, "mode": "report", "ok": ok, "verdict": verdict,
            "counts": {"passed": passed, "failed": failed, "errors": errors, "skipped": skipped},
            "failures": failures, "rows": failures,
            "cluster_params": _paste({"mode": "cluster", "failures_json": json.dumps(failures)}),
            "truncated": bool(cap),
            "past_action_summary": f"diagnose report: {verdict}" + (" (truncated)" if cap else "")}
# ------------------------------ explain ------------------------------
# Issue #244: per-frame source reads must be bounded by the output they feed.
# The old code read 1 MiB per frame (up to ~100 MiB per explain call) before
# truncate_text discarded nearly all of it. The read budget below derives
# from the snippet cap already applied to the output, so small files behave
# byte-identically while giant files stop after one bounded read.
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
            "past_action_summary": f"diagnose explain: {verdict}" + (" (truncated)" if truncated else "")}
# ------------------------------ repro ------------------------------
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
    # Issue #244: bound this 1 MiB read by the output window it feeds instead
    # of materializing the whole file before truncating.
    out_cap = max(8000, max_lines * 300)
    allowance = out_cap * 2 + 8192
    with open(resolved, "rb") as fh:
        data = fh.read(allowance + 1)
    overflow = len(data) > allowance
    if overflow:
        data = data[:allowance]
    if b"\0" in data[:8192]:
        raise ValueError("source file appears to be binary (NUL byte found)")
    all_lines = data.decode("utf-8", "replace").splitlines()
    half = max_lines // 2
    lo, hi = max(0, focus_line - 1 - half), min(len(all_lines), focus_line + half)
    window = "\n".join(f"{i + 1}: {all_lines[i]}" for i in range(lo, hi))
    src, src_tr, _ = truncate_text(window, max_chars=max(8000, max_lines * 300))
    return (src, lo + 1, resolved, str(raw),
            bool(overflow or src_tr or lo > 0 or hi < len(all_lines)), focus_line)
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
            "past_action_summary": f"diagnose repro: ready={str(ready).lower()} needs={len(needs)} "
                                   f"focus={focus}" + (" (truncated)" if truncated else "")}
# ------------------------------ cluster ------------------------------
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
def _cluster(failures, threshold, rows, n):
    cnt, parent = len(failures), list(range(len(failures)))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    shingles = [text_shingles(f.get("tokens", [])) for f in failures]
    for i in range(cnt):
        for j in range(i + 1, cnt):
            if round(dice(shingles[i], shingles[j]), 4) >= threshold:
                a, b = find(i), find(j)
                if a != b:
                    parent[max(a, b)] = min(a, b)
    groups = {}
    for i in range(cnt):
        groups.setdefault(find(i), []).append(i)
    raw = []
    for idxs in groups.values():
        rep = failures[min(idxs)]
        members, seen = [], set()
        for i in sorted(idxs):
            nm = failures[i].get("name") or f"failure#{i + 1}"
            if nm not in seen:
                seen.add(nm)
                members.append(nm)
        raw.append({"representative": _cap(rep["signature"], n), "category": rep["kind"],
                    "members": members, "count": len(idxs),
                    "reason": _CATEGORY_REASON.get(rep["kind"], "unclassified error signature"),
                    "_message": rep["message"], "_traceback": rep["traceback"],
                    "_path": rep["path"], "_line": rep.get("line", 1), "_kind": rep["kind"]})
    raw.sort(key=lambda r: (-r["count"], r["representative"]))
    truncated = len(raw) > rows
    raw = raw[:rows]
    return ([{k: v for k, v in r.items() if not k.startswith("_")} for r in raw],
            raw[0] if raw else {}, bool(truncated))
def _mode_cluster(p, rows, n):
    threshold = _float(_opts(p).get("threshold", 0.55), 0.55, 0.0, 1.0)
    failures, err, ftr = _normalize_failures(p.get("failures_json"), rows, n,
                                             _bool(_opts(p).get("failed_only", True), True))
    if err:
        return _fail("cluster", err)
    clusters, top, ctr = _cluster(failures, threshold, min(rows, 20), n)
    counts = {}
    for f in failures:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    grouped = sum(c["count"] for c in clusters if c["count"] > 1)
    repro_hint = explain_hint = selector_hint = ""
    if top:
        exc = _KIND_EXC.get(top.get("_kind", "other"), "Exception")
        msg, path, line = top.get("_message", ""), top.get("_path") or "<unknown>.py", int(top.get("_line", 1) or 1)
        tb = top.get("_traceback") or ""
        if 'File "' not in tb:
            tb = f'Traceback (most recent call last):\n  File "{path}", line {line}, in <module>\n{exc}: {msg}'
        source = f"def reproduce():\n    raise {exc}({json.dumps(msg, ensure_ascii=False)})\n"
        repro_hint = _paste({"mode": "repro", "exception_type": exc, "message": msg, "line": 2, "source": source})
        explain_hint = _paste({"mode": "explain", "text": tb})
        selector_hint = _paste({"mode": "select", "paths": top.get("members", [])})
    causes_params = _paste({"mode": "causes", "failures_json": json.dumps(failures),
                            "evidence_json": json.dumps({"symptoms": " ".join(f.get("message", "") for f in failures)[:600]})})
    return {"success": True, "mode": "cluster", "verdict": f"causes={len(clusters)} grouped={grouped}",
            "counts": {"failure_count": len(failures), "grouped_count": grouped,
                       "singletons": sum(1 for c in clusters if c["count"] == 1), "category_counts": counts},
            "clusters": clusters, "rows": clusters, "distinct_causes": len(clusters),
            "top_cause": f"{top.get('category', '?')}: {top.get('representative', '')}" if top else "",
            "repro_hint": repro_hint, "explain_hint": explain_hint, "selector_hint": selector_hint,
            "causes_params": causes_params, "truncated": bool(ftr or ctr),
            "past_action_summary": f"diagnose cluster: failures={len(failures)} causes={len(clusters)} "
                                   f"grouped={grouped} top={top.get('category', 'other') if top else 'none'}"}
# ------------------------------ causes ------------------------------
def _score_causes(failures, frames, ev, symptoms, rows, top_k):
    """One deterministic cause-ranker core (folded hypothesis_ranker)."""
    evidence = []
    for f in failures[:rows]:
        if isinstance(f, dict):
            evidence.append((" ".join(str(f.get(m) or "") for m in ("message", "reason", "error", "signature", "name")), 3))
    for fr in frames[:rows]:
        evidence.append((" ".join(str(fr.get(k) or "") for k in ("text", "source_line", "source", "func", "file")), 3)
                        if isinstance(fr, dict) else (str(fr), 3))
    for key, weight in (("changes", 2), ("errorpaths", 3), ("callsites", 3)):
        for r in (ev.get(key) or [])[:rows]:
            evidence.append((" ".join(str(r.get(k) or "") for k in
                                      ("symbol", "path", "raise", "kind", "reason", "message", "file")), weight)
                            if isinstance(r, dict) else (str(r), weight))
    if symptoms:
        evidence.append((str(symptoms)[:600], 1))
    scores, signals = {}, {}
    for category, cues in _CAUSE_SIGNALS:
        matched = []
        for text, weight in evidence:
            low = " " + " ".join(str(text).lower().split()) + " "
            for cue in cues:
                if cue in low and cue not in matched:
                    matched.append(cue)
                    scores[category] = min(30, scores.get(category, 0) + weight)
            if len(matched) >= rows:
                break
        if matched:
            signals[category] = matched[:rows]
    for f in failures[:rows]:
        cat = _CAUSE_MAP.get(str(f.get("category") or f.get("kind") or "").strip()) if isinstance(f, dict) else None
        if cat in scores:
            scores[cat] = min(30, scores[cat] + 1)
    ordered = sorted(scores, key=lambda c: (-scores[c], _CAUSE_ORDER.index(c), c))[:rows]
    return [{"category": c, "score": scores[c],
             "confidence": "high" if scores[c] >= 8 else ("medium" if scores[c] >= 4 else "low"),
             "signals": signals.get(c, [])[:top_k],
             "reason": f"{c}: " + ", ".join(signals.get(c, [])[:3])} for c in ordered]
def _mode_causes(p, rows, n, top_k):
    failures, err = _as_list(p.get("failures_json"), "failures_json")
    if err or len(failures) > _INPUT_CAP:
        return _fail("causes", err or f"failures_json has {len(failures)} rows (max {_INPUT_CAP})")
    tb = p.get("traceback_json")
    if isinstance(tb, str):
        try: tb = json.loads(tb)
        except (ValueError, TypeError): pass
    frames, err = _as_list([tb] if isinstance(tb, dict) else tb, "traceback_json")
    if err: return _fail("causes", err)
    ev = _evidence(p)
    symptoms = ev.get("symptoms") or ev.get("tokens") or ""
    if not failures and not frames and not symptoms and not any(ev.get(k) for k in ("changes", "errorpaths", "callsites")):
        return _fail("causes", "no evidence supplied (failures_json/traceback_json/evidence_json)")
    ranked = _score_causes(failures, frames, ev, symptoms, rows, top_k)
    top = ranked[0]["category"] if ranked else ""
    tie = len(ranked) > 1 and ranked[0]["score"] == ranked[1]["score"]
    pair = tuple(r["category"] for r in ranked[:2])
    disc = _DISCRIM.get(pair, f"re-run the targeted probe for {pair[0]}" if pair else "")
    repro_params = ""
    if ranked:
        cat = next((f.get("category") or f.get("kind") for f in failures if isinstance(f, dict)), "other")
        tb = {"exception_type": _KIND_EXC.get(cat, "Exception"),
              "frames": [fr for fr in frames if isinstance(fr, dict)][:rows], "message": str(symptoms)[:n]}
        repro_params = _paste({"mode": "repro", "traceback_json": json.dumps(tb),
                               "source": "def reproduce():\n    pass\n"})
    return {"success": True, "mode": "causes", "verdict": f"hypotheses={len(ranked)} top={top or 'none'}",
            "counts": {"hypothesis_count": len(ranked), "failure_count": len(failures)},
            "hypotheses": ranked, "rows": ranked, "top_cause": top, "tie": tie,
            "discriminating_test": disc, "repro_params": repro_params,
            "truncated": len(ranked) > rows,
            "past_action_summary": f"diagnose causes: hypotheses={len(ranked)} top={top or 'none'} tie={tie}"}
# ------------------------------ blame ------------------------------
def _mode_blame(p, rows, top_k, n, recency_weight):
    commits, err = _as_list(p.get("commits_json"), "commits_json")
    if err:
        return _fail("blame", err)
    if not commits or len(commits) > _INPUT_CAP:
        return _fail("blame", "commits_json must be 1..200 rows" if not commits else f"commits_json has {len(commits)} rows (max {_INPUT_CAP})")
    ev = _evidence(p)
    suspect = str(ev.get("suspect_file") or _opts(p).get("suspect_file") or "")
    symbol = str(ev.get("suspect_symbol") or _opts(p).get("suspect_symbol") or "")
    sus_tokens = _tokens(suspect + " " + symbol)
    ftokens = _tokens(ev.get("tokens") or ev.get("symptoms") or "") | _tokens(ev.get("signature") or "") | sus_tokens
    commits = [c for c in commits if isinstance(c, dict)][:min(rows, 50)]
    if not commits:
        return _fail("blame", "no usable commit rows")
    dates = [str(c.get("date") or "") for c in commits]
    order = sorted(range(len(commits)), key=lambda i: (dates[i], i))
    rec = {i: round(rank / max(1, len(commits) - 1), 4) for rank, i in enumerate(order)}
    scored = []
    for i, c in enumerate(commits):
        blob = str(c.get("message") or "") + " " + " ".join(str(f) for f in (c.get("files") or []))
        tok, path = len(ftokens & _tokens(blob)), (1 if any(t in blob.lower() for t in sus_tokens) else 0)
        score = (tok + path) / max(1, len(ftokens)) * (1 - recency_weight) + rec[i] * recency_weight
        scored.append({"hash": str(c.get("hash") or f"commit#{i + 1}"), "score": round(max(0.0, min(1.0, score)), 4),
                       "date": dates[i], "message": _cap(c.get("message"), n),
                       "signals": {"token_matches": tok, "path_match": path, "recency": rec[i]}})
    scored.sort(key=lambda r: (-r["score"], r["hash"]))
    candidates = scored[:top_k]
    tie = len(scored) > 1 and abs(scored[0]["score"] - scored[1]["score"]) < 0.05
    top = candidates[0]["hash"] if candidates else ""
    return {"success": True, "mode": "blame", "verdict": f"scored={len(scored)} top={top or 'none'}",
            "counts": {"scored_count": len(scored)}, "candidates": candidates, "rows": candidates,
            "top_commit": top, "tie": tie,
            "git_diff_hint": _paste({"operation": "diff", "commit": top}) if top else "",
            "truncated": len(commits) > 50,
            "past_action_summary": f"diagnose blame: scored {len(scored)} top={top or 'none'} tie={tie}"}
# ------------------------------ dispatch ------------------------------
def execute_diagnose(p, config, state):
    config = config if isinstance(config, dict) else {}
    state = dict(state) if isinstance(state, dict) else {}
    mode = str(p.get("mode") or "report").strip().lower()
    op = str(p.get("op") or "run").strip().lower()
    rows = _int(p.get("max_rows", config.get("max_rows", _DEF_ROWS)), _DEF_ROWS, 1, 100)
    n = _int(p.get("max_chars", config.get("max_chars", _DEF_CHARS)), _DEF_CHARS, 1, 1000)
    top_k = _int(p.get("top_k", config.get("top_k", _DEF_TOPK)), _DEF_TOPK, 1, 15)
    if op == "clear":
        return {"success": True, "mode": mode, "op": op, "verdict": "cleared", "counts": {},
                "rows": [], "truncated": False, "past_action_summary": "diagnose: cleared", "_state": _empty_state()}
    if op == "list":
        out = [{"name": k, "mode": str(v.get("mode", ""))} for k, v in sorted(state.get("sessions", {}).items())][:rows]
        return {"success": True, "mode": mode, "op": op, "verdict": f"sessions={len(out)}", "counts": {},
                "rows": out, "sessions": out, "truncated": False,
                "past_action_summary": f"diagnose: listed {len(out)} sessions", "_state": state}
    if op != "run":
        return dict(_fail(mode, f"Unknown op: {op}"), op=op)
    if mode not in _MODES:
        return _fail(mode, f"Unknown mode: {mode} (want {', '.join(_MODES)})")
    try:
        if mode == "report":
            text, tr = _read_text(p, config, n * 20)
            result = _mode_report(text, rows, n)
            result["truncated"] = bool(result.get("truncated") or tr)
        elif mode == "explain":
            text, tr = _read_text(p, config, n * 20)
            opt = _opts(p)
            result = _mode_explain(text, str(opt.get("working_dir", ".") or "."), config, rows,
                                   min(10, max(1, n // 24)), opt.get("focus_index"),
                                   _bool(opt.get("include_source", True), True))
            result["truncated"] = bool(result.get("truncated") or tr)
        elif mode == "repro":
            result = _mode_repro(p, config, n)
        elif mode == "cluster":
            result = _mode_cluster(p, rows, n)
        elif mode == "causes":
            result = _mode_causes(p, rows, n, top_k)
        else:
            result = _mode_blame(p, rows, top_k, n, _float(_opts(p).get("recency_weight", 0.3), 0.3, 0.0, 1.0))
    except Exception as e:
        result = _fail(mode, str(e))
    result.update({"success": result.get("success", False), "mode": mode, "op": op,
                   "truncated": bool(result.get("truncated")),
                   "past_action_summary": result.get("past_action_summary", f"diagnose {mode}: done")})
    work = dict(state)
    work.update({"has_executed": True, "last_mode": mode, "last_op": op, "last_error": result.get("error", ""),
                 "truncated": bool(result.get("truncated")),
                 "last": {k: v for k, v in result.items() if not k.startswith("_")}})
    name = str(_opts(p).get("name") or "").strip()[:80]
    if name and result.get("success") and mode in ("cluster", "causes", "blame"):
        sessions = dict(work.get("sessions", {}))
        sessions[name] = {"mode": mode}
        work["sessions"] = sessions
    result["_state"] = work
    result["state_json"] = _state_string(work)
    return result
def generate_diagnose_interface(p, tab_label=None):
    state = _as_dict(p.get(_STATE_KEY))
    last = state.get("last", {}) if isinstance(state.get("last"), dict) else {}
    mode, err = state.get("last_mode") or "report", state.get("last_error") or ""
    result = {"success": not err, "error": err, "mode": mode, **last} if state.get("has_executed") else None
    request = [f"  Mode: {mode}  Verdict: {_cap(last.get('verdict', ''), 120)}"]
    if state.get("truncated"):
        request.append("  ... (truncated)")
    request.append("")
    def success_lines(res):
        out = [f"  Error: {res['error']}"] if res.get("error") else []
        if mode == "report":
            for f in (last.get("failures") or [])[:8]:
                out.append(f"  {_cap(str(f.get('name', '')), 60)}: {_cap(str(f.get('reason', '')), 100)}")
        elif mode == "explain":
            for fr in (last.get("frames") or [])[:8]:
                out.append(f"  {fr.get('file', '?')}:{fr.get('line', '?')} in {_cap(str(fr.get('func', '')), 60)}")
        elif mode == "repro":
            out.extend("  " + ln for ln in str(last.get("code", "")).splitlines()[:8])
        elif mode == "cluster":
            for c in (last.get("clusters") or [])[:8]:
                out.append(f"  x{c.get('count', 0)} [{c.get('category', '?')}] {_cap(str(c.get('representative', '')), 90)}")
        elif mode == "causes":
            out.append(f"  Top: {last.get('top_cause', '')}  Tie: {bool(last.get('tie'))}")
            for h in (last.get("hypotheses") or [])[:8]:
                out.append(f"  {h.get('category', '?')} score={h.get('score', 0)} ({h.get('confidence', '')})")
            if last.get("discriminating_test"):
                out.append("  Next: " + _cap(str(last["discriminating_test"]), 120))
        else:
            for c in (last.get("candidates") or [])[:8]:
                out.append(f"  {c.get('hash', '?')} {c.get('score', 0)} {_cap(str(c.get('message', '')), 90)}")
        return out
    rendered = build_interface(_APP_ID, tab_label, request, result, success_lines, _EMPTY_HINT)
    return truncate_lines(rendered, max_lines=_INTERFACE_LINES)[0]
class DiagnoseHandler(AppHandler):
    def generate_interface(self, params, tab_label=None):
        return generate_diagnose_interface(params, tab_label=tab_label)
    def execute(self, params):
        agent_id = params.get("agent_id")
        tab_label = params.get("_tab_label") or params.get("tab_label")
        state = _as_dict(params.get(_STATE_KEY))
        if not state:
            state = _tab_state(getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or ""))
        if not state and not tab_label:
            state = _STATE.get(str(agent_id or ""), {})
        result = execute_diagnose(params, config=_config(params, self), state=state)
        new_state = result.get("_state", {})
        _STATE[str(agent_id or "")] = dict(new_state)
        if tab_label:
            # The tab is authoritative; do not also pay for the same state in
            # every execute result. Tab-less/offline callers still get it.
            result.pop("state_json", None)
            result["_update_tabs"] = [{"app_id": _APP_ID, "tab_label": tab_label,
                                       "params": {_STATE_KEY: new_state, "agent_id": agent_id}}]
        return result
    def get_action_summary(self, params, result):
        return result.get("past_action_summary") or f"diagnose: {result.get('mode', 'report')}"
