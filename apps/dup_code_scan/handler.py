"""dup_code_scan — deterministic, read-only AST clone detector.

Parses (never imports or executes) path-guarded working-dir ``.py`` files or
bounded inline sources, tokenizes each function/method body into a normalized
token stream (identifiers + keywords + literal placeholders, comments and
whitespace stripped), computes a fixed shingle-dice similarity and emits capped
clone pairs with per-risk counts, a ``clean`` flag and ready-to-paste
``read_from_file`` / ``change_impact`` params. Results are echoed into this
app's own tab via ``_update_tabs`` (tab-authoritative — no process global).
Pure stdlib, read-only: no shell, writes, network or execution of scanned code.
Imports only core.app.app_manager.AppHandler and apps._lib.*.
"""
from __future__ import annotations

import ast
import json
import os
import re
from collections import Counter
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import PathAccessError, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "dup_code_scan"
_VALID_OPS = ("scan", "list", "clear")
_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 200
_MAX_UNITS_CAP = 400
_MAX_PAIRS_CAP = 60
_MAX_CHARS_CAP = 500
_MAX_SKIPPED_CAP = 50
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = 'Not executed yet. Execute with {"paths_json":"[\\"a.py\\",\\"b.py\\"]"}.'


# --------------------------------------------------------------------------- #
# small coercion / parsing helpers
# --------------------------------------------------------------------------- #
def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _coerce_float(value, default: float, lo: float, hi: float) -> float:
    try:
        f = float(value)
    except (TypeError, ValueError):
        f = default
    if f != f:  # NaN guard
        f = default
    return max(lo, min(hi, f))


def _clean(value, max_chars: int = 260) -> str:
    text = str(value) if value is not None else ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text).strip()
    out, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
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


def _parse_json_list(raw, field: str, default="[]") -> list:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raw = default
    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"{field} must be a JSON list: {exc}") from exc
    if not isinstance(parsed, (list, tuple)):
        raise ValueError(f"{field} must be a JSON list")
    return list(parsed)


def _parse_sources(raw) -> list[dict]:
    items = _parse_json_list(raw, "sources_json", "[]")
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("sources_json entries must be {name, code} objects")
        name = item.get("name")
        code = item.get("code")
        if not isinstance(name, str) or not isinstance(code, str):
            raise ValueError("sources_json entries must be {name, code} strings")
        out.append({"name": name, "code": code})
    return out


def _parse_paths(raw) -> list[str]:
    items = _parse_json_list(raw, "paths_json", "[]")
    out: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ValueError("paths_json must be a JSON list of strings")
        if item.strip():
            out.append(item.strip())
    return out


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


def _parse_obj(raw):
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return dict(parsed) if isinstance(parsed, dict) else None
    return None


# --------------------------------------------------------------------------- #
# guarded file discovery + reading
# --------------------------------------------------------------------------- #
def _collect_paths(paths: list[str], base: str, cfg: dict,
                   skipped: list, max_chars: int) -> list[str]:
    files: list[str] = []
    seen: set[str] = set()

    def add(fp: str, root: str) -> None:
        fp = os.path.normpath(fp)
        if not os.path.isfile(fp):
            return
        if not _within(os.path.realpath(fp), os.path.realpath(root)):
            return
        if fp in seen:
            return
        seen.add(fp)
        files.append(fp)

    if paths:
        for raw in paths:
            rp = _clean(raw, 2000)  # never mangle a path with the per-field char cap
            if not rp:
                continue
            candidate = rp if os.path.isabs(rp) else os.path.join(base, rp)
            resolved = resolve_fs_path(candidate, app_config=cfg,
                                       default=base, must_exist=False)
            if os.path.isdir(resolved):
                for dirpath, dirnames, filenames in os.walk(
                        resolved, topdown=True, followlinks=False):
                    dirnames[:] = sorted(
                        (d for d in dirnames if d not in _EXCLUDE_DIRS), key=str.lower)
                    for name in sorted(filenames, key=str.lower):
                        if name.endswith(".py"):
                            add(os.path.join(dirpath, name), resolved)
            elif os.path.isfile(resolved):
                add(resolved, os.path.dirname(resolved) or base)
            else:
                skipped.append({"path": rp, "reason": _clean("path not found", max_chars)})
    else:
        # default: scan the working dir tree for .py files
        root = resolve_fs_path(base, app_config=cfg, default=base, must_exist=False)
        if os.path.isdir(root):
            for dirpath, dirnames, filenames in os.walk(
                    root, topdown=True, followlinks=False):
                dirnames[:] = sorted(
                    (d for d in dirnames if d not in _EXCLUDE_DIRS), key=str.lower)
                for name in sorted(filenames, key=str.lower):
                    if name.endswith(".py"):
                        add(os.path.join(dirpath, name), root)
    return files


def _read_source(fp: str, byte_cap: int):
    try:
        if os.path.getsize(fp) > byte_cap:
            return None, True, "oversized file skipped"
        with open(fp, "rb") as fh:
            data = fh.read(byte_cap + 1)
    except OSError as exc:
        return None, False, f"unreadable: {type(exc).__name__}"
    if len(data) > byte_cap:
        return None, True, "oversized file skipped"
    if b"\0" in data[:8192]:
        return None, False, "binary file skipped"
    return data.decode("utf-8", errors="replace"), False, ""


def _display_path(fp: str, base: str) -> str:
    rel = os.path.relpath(fp, base)
    return rel.replace(os.sep, "/") if not rel.startswith("..") else os.path.basename(fp)


# --------------------------------------------------------------------------- #
# tokenization + similarity (parse-only, deterministic)
# --------------------------------------------------------------------------- #
def _tokenize(node) -> list[str]:
    """Normalized token stream for a function body: identifiers + keywords +
    literal placeholders; whitespace/comments/literal values stripped."""
    toks: list[str] = []
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            toks.append(n.id.lower())
        elif isinstance(n, ast.Attribute):
            toks.append(n.attr.lower())
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            toks.append(n.name.lower())
        elif isinstance(n, ast.arg):
            toks.append(n.arg.lower())
        elif isinstance(n, ast.keyword) and n.arg:
            toks.append(n.arg.lower())
        elif isinstance(n, ast.Constant):
            if isinstance(n.value, (str, bytes, int, float, complex, bool)):
                toks.append("<LIT>")
        elif isinstance(n, (ast.operator, ast.cmpop, ast.unaryop, ast.boolop)):
            toks.append(type(n).__name__.lower())
    return toks


def _collect_units(rel: str, tree, min_tokens: int, max_chars: int):
    """Return (units, short_notes). Short functions are reported, not compared."""
    units: list[dict] = []
    short: list[dict] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            toks = _tokenize(node)
            if len(toks) < min_tokens:
                short.append({
                    "path": _clean(rel, max_chars),
                    "reason": _clean(
                        f"short function {node.name} ({len(toks)}<{min_tokens} tokens)",
                        max_chars),
                })
                continue
            units.append({
                "file": _clean(rel, max_chars),
                "line": int(getattr(node, "lineno", 0) or 0),
                "name": _clean(node.name, max_chars),
                "tokens": toks,
            })
    return units, short


def _shingles(toks: list[str]) -> Counter:
    sh: Counter = Counter()
    if len(toks) < 3:
        sh[tuple(toks)] += 1
        return sh
    for i in range(len(toks) - 1):
        sh[(toks[i], toks[i + 1])] += 1
    for i in range(len(toks) - 2):
        sh[(toks[i], toks[i + 1], toks[i + 2])] += 1
    return sh


def _dice(a: Counter, b: Counter) -> tuple[float, int]:
    shared = sum((a & b).values())
    total = sum(a.values()) + sum(b.values())
    return (2.0 * shared / total if total else 0.0), shared


# --------------------------------------------------------------------------- #
# core execution
# --------------------------------------------------------------------------- #
def _fail(error: str, op: str = "scan") -> dict:
    return {
        "success": False,
        "op": op,
        "files_scanned": 0, "units": 0, "pairs": [], "dup_count": 0,
        "exact_count": 0, "clean": True, "read_hint": "", "impact_hint": "",
        "skipped": [], "truncated": False, "error": error,
        "past_action_summary": f"dup_code_scan failed: {error}",
    }


def _run_scan(params: dict, cfg: dict, op: str) -> dict:
    min_tokens = _coerce_int(
        params.get("min_tokens", cfg.get("min_tokens", 12)), 12, 4, 100)
    threshold = _coerce_float(
        params.get("threshold", cfg.get("threshold", 0.8)), 0.8, 0.0, 1.0)
    exact_threshold = _coerce_float(
        params.get("exact_threshold", cfg.get("exact_threshold", 0.98)), 0.98, 0.0, 1.0)
    max_files = _coerce_int(
        params.get("max_files", cfg.get("max_files", 60)), 60, 1, _MAX_FILES_CAP)
    max_units = _coerce_int(
        params.get("max_units", cfg.get("max_units", 200)), 200, 1, _MAX_UNITS_CAP)
    max_pairs = _coerce_int(
        params.get("max_pairs", cfg.get("max_pairs", 20)), 20, 1, _MAX_PAIRS_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 200)), 200, 1, _MAX_CHARS_CAP)
    base = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."

    try:
        paths = _parse_paths(params.get("paths_json", cfg.get("paths_json", "[]")))
        inline = _parse_sources(params.get("sources_json", cfg.get("sources_json", "[]")))
    except ValueError as exc:
        return _fail(str(exc), op)

    skipped: list[dict] = []
    truncated = False
    parsed: list[tuple[str, str, str]] = []  # (display name, source text, abs path or "")

    # Only walk the working dir when no inline sources are supplied; an inline-
    # only scan must not read the filesystem at all.
    files: list[str] = []
    if paths or not inline:
        try:
            files = _collect_paths(paths, base, cfg, skipped, max_chars)
        except (PathAccessError, Exception) as exc:
            out = path_error_result(exc, "")
            out.update(_fail(out.get("error", str(exc)), op))
            out["success"] = False
            return out

    total_bytes = 0
    for fp in files:
        text, file_trunc, reason = _read_source(fp, _MAX_FILE_BYTES)
        truncated = truncated or file_trunc
        if text is None:
            if reason:
                skipped.append({"path": _display_path(fp, base),
                                "reason": _clean(reason, max_chars)})
            continue
        total_bytes += len(text)
        if total_bytes > _MAX_TOTAL_BYTES:
            truncated = True
            break
        parsed.append((_display_path(fp, base), text, fp))

    for src in inline:
        parsed.append((_clean(src["name"], max_chars), src["code"], ""))

    if len(parsed) > max_files:
        truncated = True
        parsed = parsed[:max_files]

    units: list[dict] = []
    for rel, text, abspath in parsed:
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:
            skipped.append({
                "path": rel,
                "reason": _clean(f"syntax error line {exc.lineno}: {exc.msg}", max_chars),
            })
            continue
        new_units, short_notes = _collect_units(rel, tree, min_tokens, max_chars)
        for u in new_units:
            u["abspath"] = abspath
        for u in new_units:
            if len(units) < max_units:
                units.append(u)
            else:
                truncated = True
        for note in short_notes:
            if len(skipped) < _MAX_SKIPPED_CAP:
                skipped.append(note)
            else:
                truncated = True
    if len(skipped) > _MAX_SKIPPED_CAP:
        truncated = True
        skipped = skipped[:_MAX_SKIPPED_CAP]

    shingle_map = [_shingles(u["tokens"]) for u in units]
    raw_pairs: list[dict] = []
    for i in range(len(units)):
        for j in range(i + 1, len(units)):
            sim, shared = _dice(shingle_map[i], shingle_map[j])
            if sim + 1e-12 < threshold:
                continue
            a, b = units[i], units[j]
            kind = "exact" if sim + 1e-12 >= exact_threshold else "near"
            reason = ("identical after literal normalization" if kind == "exact"
                      else "near-identical token stream")
            raw_pairs.append({
                "a": {"file": a["file"], "line": a["line"], "name": a["name"],
                      "abspath": a.get("abspath", "")},
                "b": {"file": b["file"], "line": b["line"], "name": b["name"],
                      "abspath": b.get("abspath", "")},
                "similarity": round(sim, 4),
                "shared_tokens": shared,
                "kind": kind,
                "reason": _clean(reason, max_chars),
            })

    raw_pairs.sort(key=lambda p: (-p["similarity"], p["a"]["file"], p["a"]["line"],
                                  p["a"]["name"], p["b"]["file"], p["b"]["line"]))
    dup_count = len(raw_pairs)
    exact_count = sum(1 for p in raw_pairs if p["kind"] == "exact")
    pairs = raw_pairs[:max_pairs]
    if dup_count > len(pairs):
        truncated = True
    clean = dup_count == 0

    read_hint = ""
    impact_hint = ""
    if pairs:
        top = pairs[0]
        a = top["a"]
        target_path = a.get("abspath") or os.path.join(base, a["file"])
        read_hint = json.dumps({
            "app_id": "read_from_file",
            "action": {"filePath": target_path, "max_chars": 2000},
        }, ensure_ascii=False)
        impact_hint = json.dumps({
            "app_id": "change_impact",
            "action": {"target": a["name"], "paths": os.path.basename(target_path),
                       "working_dir": os.path.dirname(target_path), "op": "build"},
        }, ensure_ascii=False)
    else:
        read_hint = 'clean: no clone pair at threshold; scan with {"paths_json":"[...]"}'
        impact_hint = ""

    summary = (
        f"dup_code_scan: files={len(parsed)} units={len(units)} "
        f"pairs={dup_count} exact={exact_count} clean={'yes' if clean else 'no'}"
        + (" (truncated)" if truncated else "")
    )
    return {
        "success": True,
        "op": op,
        "files_scanned": len(parsed),
        "units": len(units),
        "pairs": pairs,
        "dup_count": dup_count,
        "exact_count": exact_count,
        "clean": clean,
        "read_hint": read_hint,
        "impact_hint": impact_hint,
        "skipped": skipped,
        "truncated": truncated,
        "past_action_summary": summary,
    }


# --------------------------------------------------------------------------- #
# own-tab state read-back (tab-authoritative, no process global)
# --------------------------------------------------------------------------- #
def _tab_field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec) -> dict:
    params = {}
    raw_params = _tab_field(rec, "params")
    app_id = _tab_field(rec, "app_id", "")
    tab_label = _tab_field(rec, "tab_label")
    if raw_params:
        if isinstance(raw_params, dict):
            params = raw_params
        else:
            try:
                params = json.loads(raw_params) or {}
            except (ValueError, TypeError):
                params = {}
    if not isinstance(params, dict):
        params = {}
    return {"app_id": app_id or "", "tab_label": tab_label or None, "params": params}


def _live_tabs(ctx, agent_id: str, max_tabs: int = 200) -> list[dict]:
    if not agent_id:
        return []
    finder = getattr(ctx, "list_open_tabs", None)
    if callable(finder):
        try:
            rows = finder(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    records = None
    lister = getattr(mgr, "list_open_apps", None)
    if callable(lister):
        try:
            records = lister(agent_id)
        except Exception:
            records = None
    if records is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max_tabs),
                )
            except Exception:
                records = None
    return [_normalise_tab(r) for r in (records or [])]


def _prior_result(params: dict, handler: Optional[AppHandler]) -> Optional[dict]:
    for key in ("result", "last_result", "scan_state"):
        explicit = _parse_obj(params.get(key))
        if explicit is not None and explicit.get("success") is not None:
            return explicit
    ctx = getattr(handler, "ctx", None)
    agent_id = str(params.get("agent_id", "") or "")
    tab_label = params.get("_tab_label") or params.get("tab_label")
    for tab in _live_tabs(ctx, agent_id):
        if tab.get("app_id") != _APP_ID:
            continue
        if tab_label and tab.get("tab_label") not in (None, tab_label):
            continue
        candidate = tab["params"].get("result")
        if candidate is None:
            candidate = tab["params"].get("scan_state")
        state = _parse_obj(candidate)
        if state is not None and state.get("success") is not None:
            return state
    return None


def _empty_result(op: str) -> dict:
    return {
        "success": True,
        "op": op,
        "files_scanned": 0, "units": 0, "pairs": [], "dup_count": 0,
        "exact_count": 0, "clean": True, "read_hint": "", "impact_hint": "",
        "skipped": [], "truncated": False,
        "past_action_summary": f"dup_code_scan: {op} (empty)",
    }


def execute_dup_code_scan(params: dict, cfg: dict,
                          handler: Optional[AppHandler] = None) -> dict:
    op = str(params.get("op") or "scan").strip().lower()
    if op not in _VALID_OPS:
        return _fail(f"unknown op: {op} (want {'|'.join(_VALID_OPS)})", op)

    if op == "clear":
        result = _empty_result("clear")
        result["hint"] = "scan state cleared; run op=scan to repopulate"
        return result

    if op == "list":
        prior = _prior_result(params, handler)
        if prior is None:
            return _fail("no scan result in tab state (run op=scan first)", op)
        prior = dict(prior)
        prior["op"] = "list"
        prior["past_action_summary"] = (
            f"dup_code_scan (list): pairs={prior.get('dup_count', 0)} "
            f"clean={'yes' if prior.get('clean') else 'no'}"
        )
        return prior

    return _run_scan(params, cfg, op)


# --------------------------------------------------------------------------- #
# interface + handler
# --------------------------------------------------------------------------- #
def generate_dup_code_scan_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("paths_json"):
        request_lines.append(f"  Paths: {params['paths_json']}")

    def success_lines(res: dict):
        lines = [
            f"  Files: {res.get('files_scanned', 0)}  Units: {res.get('units', 0)}  "
            f"Pairs: {res.get('dup_count', 0)}  Exact: {res.get('exact_count', 0)}  "
            f"Clean: {'yes' if res.get('clean') else 'no'}",
        ]
        rows: list[str] = []
        for p in res.get("pairs", []):
            a, b = p.get("a", {}), p.get("b", {})
            rows.append(
                f"{p.get('kind', '')} {a.get('file', '')}:{a.get('line', '')} "
                f"{a.get('name', '')} ~ {b.get('file', '')}:{b.get('line', '')} "
                f"{b.get('name', '')} ({p.get('similarity', 0)})")
        for s in res.get("skipped", []):
            rows.append(f"skip: {s.get('path', '')} ({s.get('reason', '')})")
        if rows:
            preview, pre_trunc, _, _ = truncate_lines(
                "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
            )
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
            if pre_trunc:
                lines.append("  ... (rows truncated)")
        if res.get("read_hint"):
            lines.append(f"  Next: {res['read_hint']}")
        if res.get("impact_hint"):
            lines.append(f"  Impact: {res['impact_hint']}")
        hint = res.get("hint")
        if hint:
            lines.append(f"  Hint: {hint}")
        if res.get("truncated"):
            lines.append("  (capped: files/units/pairs/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class DupCodeScanHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_dup_code_scan_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_dup_code_scan(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "paths_json": params.get("paths_json", "[]"),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"dup_code_scan failed: {result.get('error', 'unknown error')}"
        return (
            f"dup_code_scan: files={result.get('files_scanned', 0)} "
            f"pairs={result.get('dup_count', 0)} "
            f"clean={'yes' if result.get('clean') else 'no'}"
        )
