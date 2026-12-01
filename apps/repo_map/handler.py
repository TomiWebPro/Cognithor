"""repo_map — deterministic, read-only repository orientation builder.

Parses (never imports or executes) a capped, path-guarded working-dir ``.py``
tree or bounded inline ``sources_json``, infers per-module roles, entry points,
per-directory summaries and a cycle-safe first-party import layer hint, and
emits a compact capped map with ready-to-paste code_outline / read_from_file /
change_impact / call_site_audit params. Results are echoed into this app's own
tab via ``_update_tabs`` (tab-authoritative, with ``state_json`` seed/transplant
for the offline path). Pure stdlib, read-only: no shell, writes, network or
execution of scanned code. Imports only core.app.app_manager.AppHandler and
apps._lib.*.
"""
from __future__ import annotations

import ast
import fnmatch
import json
import os
import re
import sys
from collections import Counter
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "repo_map"
_VALID_OPS = ("map", "clear")
_MAX_TABS = 200

# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# Canonical set + this app's .eggs extra; gate owns the shared copy (see
# proposals/_lib-requests.md) and must keep that extra via an argument.
_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", ".eggs", "dist", "build",
}
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MAIN_GUARD_RE = re.compile(r'__name__\s*==\s*["\']__main__["\']')

_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 60
_MAX_DIRS_CAP = 30
_MAX_CHARS_CAP = 500
_MAX_ENTRIES = 10
_MAX_LAYERS = 12
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_HINT_CHARS = 600

# Fixed role keyword table, matched (word-boundary) against path first, then
# docstring first line. Order = priority (first match wins).
_ROLE_TABLE = (
    ("cli", ("cli", "main", "__main__")),
    ("test", ("test", "spec_")),
    ("api", ("api", "route", "view")),
    ("service", ("service", "worker")),
    ("core", ("core", "engine", "domain")),
    ("model", ("model", "schema")),
    ("config", ("config", "settings")),
    ("util", ("util", "helper")),
    ("migration", ("migration",)),
    ("script", ("script", "tool")),
)
_ROLE_PRIORITY = {"cli": 0, "core": 1, "api": 2, "service": 3, "entry": 4}

# Conservative fallback for interpreters without sys.stdlib_module_names.
_FALLBACK_STDLIB = {
    "abc", "argparse", "array", "ast", "asyncio", "base64", "bisect", "builtins",
    "calendar", "collections", "concurrent", "configparser", "contextlib", "copy",
    "csv", "ctypes", "dataclasses", "datetime", "decimal", "difflib", "email",
    "enum", "errno", "fnmatch", "fractions", "functools", "gc", "getopt", "glob",
    "gzip", "hashlib", "heapq", "hmac", "html", "http", "importlib", "inspect",
    "io", "ipaddress", "itertools", "json", "keyword", "linecache", "locale",
    "logging", "lzma", "math", "mimetypes", "multiprocessing", "operator", "os",
    "pathlib", "pickle", "pkgutil", "platform", "pprint", "queue", "random", "re",
    "reprlib", "secrets", "shlex", "shutil", "signal", "socket", "sqlite3",
    "ssl", "stat", "statistics", "string", "struct", "subprocess", "sys",
    "tarfile", "tempfile", "textwrap", "threading", "time", "timeit", "token",
    "tokenize", "traceback", "types", "typing", "unicodedata", "unittest", "urllib",
    "uuid", "warnings", "weakref", "xml", "zipfile", "zlib",
}
_STDLIB = frozenset(getattr(sys, "stdlib_module_names", _FALLBACK_STDLIB))

_EMPTY_HINT = ('Not executed yet. Execute with {"sources_json":['
               '{"path":"pkg/cli.py","text":"..."}]} or {"working_dir":"."}.')


# --------------------------------------------------------------------------- #
# small coercion / parsing helpers                                            #
# --------------------------------------------------------------------------- #
def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean(value, max_chars: int = 200) -> str:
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


def _parse_globs(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [p.strip() for p in str(raw).replace("\n", ",").split(",") if p.strip()]


def _path_matches(rel: str, includes: list[str], excludes: list[str]) -> bool:
    p = rel.replace(os.sep, "/")
    if includes and not any(fnmatch.fnmatch(p, g) for g in includes):
        return False
    if any(fnmatch.fnmatch(p, g) for g in excludes):
        return False
    return True


# #167: local stand-in for apps/_lib/fs.py::display_path (gate owns _lib/).
# Both live copies share this core; see proposals/_lib-requests.md for the
# shared-helper request. POSIX separators, basename fallback outside `base`.
def _display_path_core(path: str, base: str) -> str:
    try:
        rel = os.path.relpath(path, base)
    except ValueError:
        return os.path.basename(path)
    return rel.replace("\\", "/") if not rel.startswith("..") else os.path.basename(path)


def _display_path(path: str, base: str) -> str:
    return _display_path_core(path, base)


# --------------------------------------------------------------------------- #
# source loading: inline (offline) or guarded disk walk                       #
# --------------------------------------------------------------------------- #
def _load_inline(raw, max_files: int):
    """Return (sources, skipped, truncated, error) for a {path,text} list."""
    try:
        loaded = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError) as exc:
        return [], [], False, f"malformed sources_json: {type(exc).__name__}"
    if not isinstance(loaded, list):
        return [], [], False, "sources_json must be a JSON list of {path,text}"
    sources: list[dict] = []
    skipped: list[dict] = []
    truncated = False
    for item in loaded:
        if len(sources) >= max_files:
            truncated = True
            break
        if not isinstance(item, dict) or item.get("text") is None:
            continue
        text = str(item["text"])
        path = _clean(item.get("path") or "(inline)", 300) or "(inline)"
        if len(text) > _MAX_FILE_BYTES:
            text = text[:_MAX_FILE_BYTES]
            truncated = True
        sources.append({"path": path, "text": text, "abspath": ""})
    return sources, skipped, truncated, ""


def _load_disk(params: dict, cfg: dict, includes: list[str], excludes: list[str],
               max_files: int):
    """Return (sources, skipped, truncated, root_display, error)."""
    wd_raw = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."
    skipped: list[dict] = []
    try:
        base = resolve_fs_path(wd_raw, app_config=cfg, default=".",
                               must_exist=True, expect="dir")
    except Exception as exc:
        res = path_error_result(exc, wd_raw)
        return [], [], False, _clean(wd_raw, 300), res.get("error", str(exc))

    real_base = os.path.realpath(base)
    # #221: stop the walk at the cap instead of collecting the full tree and
    # truncating only while parsing. Local stand-in for the gate-owned walker.
    candidates: list[str] = []
    walk_truncated = False
    for dirpath, dirnames, filenames in os.walk(base, topdown=True, followlinks=False):
        if walk_truncated:
            break
        dirnames[:] = sorted((d for d in dirnames if d not in _EXCLUDE_DIRS), key=str.lower)
        for name in sorted(filenames, key=str.lower):
            if not name.endswith(".py"):
                continue
            fp = os.path.join(dirpath, name)
            rel = _display_path(fp, base)
            if not _path_matches(rel, includes, excludes):
                continue
            if len(candidates) >= max_files:
                walk_truncated = True
                break
            candidates.append(fp)

    sources: list[dict] = []
    truncated = walk_truncated
    total_bytes = 0
    for fp in candidates:
        if len(sources) >= max_files:
            truncated = True
            break
        rel = _display_path(fp, base)
        try:
            resolved = resolve_fs_path(fp, app_config=cfg, default=base,
                                       must_exist=True, expect="file")
            if os.path.commonpath([os.path.realpath(resolved), real_base]) != real_base:
                raise ValueError("symlink escapes project root")
        except Exception as exc:
            skipped.append({"path": rel, "reason": _clean(str(exc), 200)})
            continue
        try:
            if os.path.getsize(fp) > _MAX_FILE_BYTES:
                skipped.append({"path": rel, "reason": "oversized file skipped"})
                truncated = True
                continue
            with open(fp, "rb") as fh:
                data = fh.read(_MAX_FILE_BYTES + 1)
        except OSError as exc:
            skipped.append({"path": rel, "reason": f"unreadable: {type(exc).__name__}"})
            continue
        if len(data) > _MAX_FILE_BYTES:
            skipped.append({"path": rel, "reason": "oversized file skipped"})
            truncated = True
            continue
        if b"\0" in data[:8192]:
            skipped.append({"path": rel, "reason": "binary file skipped"})
            continue
        text = data.decode("utf-8", errors="replace")
        total_bytes += len(text)
        if total_bytes > _MAX_TOTAL_BYTES:
            truncated = True
            break
        sources.append({"path": rel, "text": text, "abspath": resolved})
    return sources, skipped, truncated, wd_raw, ""


# --------------------------------------------------------------------------- #
# deterministic AST parsing (parse only — never import/execute)               #
# --------------------------------------------------------------------------- #
def _word_hit(haystack: str, words) -> bool:
    """Match a keyword as an identifier token (cli.py, test_engine, tests,
    __main__, spec_helper) without matching substrings like 'main' in 'domain'."""
    toks = [t for t in re.split(r"[^0-9a-z]+", str(haystack).lower()) if t]
    for word in words:
        key = str(word).lower().strip("_")
        if not key:
            continue
        for tok in toks:
            if tok == key or (tok.startswith(key) and len(tok) > len(key)
                              and tok[len(key)] in ("s", "_")):
                return True
    return False


def _infer_role(path: str, doc: str) -> str:
    low_path = path.lower().replace(os.sep, "/")
    low_doc = doc.lower()
    for role, words in _ROLE_TABLE:
        if _word_hit(low_path, words) or _word_hit(low_doc, words):
            return role
    return "module"


def _main_guard(tree) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            test = node.test
            if isinstance(test, ast.Compare) and any(
                    isinstance(c, ast.Constant) and c.value == "__main__"
                    for c in test.comparators):
                if any(isinstance(n, ast.Name) and n.id == "__name__"
                       for n in ast.walk(test.left)):
                    return True
        # Legacy regex fallback over unparsed text is applied by caller.
    return False


def _import_name(node) -> str:
    if isinstance(node, ast.Import):
        return node.names[0].name if node.names else ""
    if isinstance(node, ast.ImportFrom):
        return "." * (node.level or 0) + (node.module or "")
    return ""


def _parse_module(src: dict, max_chars: int):
    """Return (module_dict, entry_rows, skip_rows) — skip_rows empty on success."""
    path = src["path"]
    text = src["text"]
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return None, [], [{"path": path,
                           "reason": _clean(f"syntax error line {exc.lineno}: {exc.msg}", max_chars)}]
    except (ValueError, MemoryError) as exc:
        return None, [], [{"path": path,
                           "reason": _clean(f"parse failed: {type(exc).__name__}", max_chars)}]

    doc = ""
    doc_node = ast.get_docstring(tree, clean=True)
    if doc_node:
        doc = _clean(doc_node.splitlines()[0], max_chars)

    defs: list[str] = []
    classes: list[str] = []
    imports: list[str] = []
    main_symbols: list[str] = []
    guard = _MAIN_GUARD_RE.search(text) is not None or _main_guard(tree)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.append(node.name)
            if node.name == "main":
                main_symbols.append(node.name)
        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            imp = _import_name(node)
            if imp:
                imports.append(imp)

    loc = len(text.splitlines())
    role = _infer_role(path, doc)
    module = {
        "path": path,
        "role": role,
        "doc": doc,
        "defs": defs[:12],
        "classes": classes[:12],
        "imports_raw": imports[:20],
        "imports": {},
        "loc": loc,
        "layer": 0,
        "reason": _clean(f"role={role} from path/doc", max_chars),
        "_abspath": src.get("abspath", ""),
        "_has_entry": False,
        "_main_symbol": main_symbols[0] if main_symbols else "",
    }

    entries: list[dict] = []
    base = os.path.basename(path)
    if base == "__main__.py":
        entries.append({"path": path, "kind": "main_module", "symbol": "",
                        "reason": "package __main__.py"})
    if guard:
        entries.append({"path": path, "kind": "guard", "symbol": "main",
                        "reason": "if __name__ == '__main__' guard"})
    for sym in main_symbols[:1]:
        entries.append({"path": path, "kind": "main_func", "symbol": sym,
                        "reason": "top-level def main"})
    if entries:
        module["_has_entry"] = True
    return module, entries, []


# --------------------------------------------------------------------------- #
# inference: import classes, dirs, layers, ranking, hints                     #
# --------------------------------------------------------------------------- #
def _first_segment(name: str) -> str:
    name = name.lstrip(".")
    return name.split(".")[0] if name else ""


def _classify_and_layers(modules: list[dict], max_chars: int):
    """Fill per-module import counts/layers; return layers rows."""
    top_names: set[str] = set()
    for m in modules:
        parts = [p for p in m["path"].replace("\\", "/").split("/") if p]
        for p in parts:
            top_names.add(os.path.splitext(p)[0])
        if parts:
            top_names.add(parts[0])
    # Resolve first-party imports to a representative scanned module path.
    paths = [m["path"] for m in modules]

    def resolve_dep(name: str) -> str:
        clean = name.lstrip(".")
        dotted = clean.replace(".", "/")
        seg = clean.split(".")[0]
        candidates: list[str] = []
        for p in paths:
            if p == dotted + ".py" or p.startswith(dotted + "/"):
                candidates.append(p)
        if not candidates:  # fall back to the top-level package/dir
            for p in paths:
                if p == seg + ".py" or p.startswith(seg + "/"):
                    candidates.append(p)
        candidates.sort(key=lambda p: (0 if p == dotted + ".py" else 1,
                                       1 if p.endswith("__init__.py") else 0, p))
        return candidates[0] if candidates else ""

    deps: dict[str, set[str]] = {}
    for m in modules:
        counts = {"stdlib": 0, "first_party": 0, "external": 0}
        m_deps: set[str] = set()
        for raw in m.get("imports_raw", []):
            seg = _first_segment(raw)
            if not seg:
                continue
            if not raw.startswith(".") and seg in _STDLIB:
                counts["stdlib"] += 1
            elif seg in top_names or raw.startswith("."):
                counts["first_party"] += 1
                target = resolve_dep(raw)
                if target and target != m["path"]:
                    m_deps.add(target)
            else:
                counts["external"] += 1
        m["imports"] = counts
        m.pop("imports_raw", None)
        deps[m["path"]] = m_deps

    memo: dict[str, int] = {}

    def depth(path: str, stack: frozenset) -> int:
        if path in memo:
            return memo[path]
        if path in stack:  # cycle-safe break
            return 0
        best = 0
        for dep in sorted(deps.get(path, ())):
            best = max(best, 1 + depth(dep, stack | {path}))
        memo[path] = best
        return best

    layers: list[dict] = []
    for m in modules:
        d = depth(m["path"], frozenset())
        m["layer"] = d
        dep_list = sorted(deps.get(m["path"], ()))
        if dep_list:
            layers.append({
                "module": m["path"],
                "depth": d,
                "depends_on": [_clean(x, max_chars) for x in dep_list[:6]],
            })
    layers.sort(key=lambda r: (-r["depth"], r["module"]))
    return layers[:_MAX_LAYERS]


def _build_dirs(modules: list[dict], max_dirs: int, max_chars: int):
    groups: dict[str, list[dict]] = {}
    for m in modules:
        parts = [p for p in m["path"].replace("\\", "/").split("/") if p]
        key = parts[0] if len(parts) > 1 else "(root)"
        groups.setdefault(key, []).append(m)

    dirs: list[dict] = []
    for key in sorted(groups):
        rows = groups[key]
        roles = Counter(r["role"] for r in rows)
        dominant = roles.most_common(1)[0][0] if roles else "module"
        edges = sum(r.get("imports", {}).get("first_party", 0) for r in rows)
        dirs.append({
            "dir": _clean(key, max_chars),
            "files": len(rows),
            "loc": sum(r["loc"] for r in rows),
            "dominant_role": dominant,
            "import_edges": edges,
            "reason": _clean(f"{len(rows)} files, dominant role {dominant}", max_chars),
        })
    return dirs[:max_dirs], len(groups)


def _rank_modules(modules: list[dict]):
    def key(m):
        return (_ROLE_PRIORITY.get(m["role"], 9),
                0 if m.get("_has_entry") else 1,
                -m["loc"], m["path"])
    return sorted(modules, key=key)


def _json_hint(obj: dict) -> str:
    out, _, _ = truncate_text(json.dumps(obj, ensure_ascii=False),
                             max_chars=_HINT_CHARS, marker="...")
    return out


def _hints(modules: list[dict], entries: list[dict]):
    if not modules:
        return "", "", ""
    top = modules[0]
    top_path = top["path"]
    top_abs = top.get("_abspath") or top_path
    outline_hint = _json_hint({"app_id": "code_outline",
                               "action": {"mode": "outline", "path": top_abs}})
    # Prefer the entry module as the read/impact target (disk scans carry abspath).
    target_path, target_abs = top_path, top_abs
    if entries:
        ep = entries[0].get("path", "")
        for m in modules:
            if m["path"] == ep:
                target_path = ep
                target_abs = m.get("_abspath") or ep
                break
    read_hint = _json_hint({"app_id": "read_from_file",
                            "action": {"filePath": target_abs, "max_chars": 2000}})
    symbol = ""
    for e in entries:
        if e.get("symbol"):
            symbol = e["symbol"]
            break
    if not symbol:
        symbol = next((d for d in top.get("defs", []) if not d.startswith("_")), "")
    impact_hint = _json_hint({
        "app_id": "change_impact",
        "action": {"target": symbol, "func": symbol,
                   "paths": os.path.basename(target_path),
                   "working_dir": os.path.dirname(target_abs) or ".",
                   "also": "call_site_audit"},
    })
    return outline_hint, read_hint, impact_hint


# --------------------------------------------------------------------------- #
# state seed/transplant (tab-authoritative offline path)                       #
# --------------------------------------------------------------------------- #
def _field(rec, name: str, default=None):
    try:
        if isinstance(rec, dict) and name in rec:
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _parse_state(raw) -> Optional[dict]:
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or "modules" not in data:
        return None
    return data


def _state_from(params: dict, handler: Optional[AppHandler]) -> Optional[dict]:
    seeded = _parse_state(params.get("state_json"))
    if seeded is not None:
        return seeded
    ctx = getattr(handler, "ctx", None)
    agent_id = str(params.get("agent_id") or "")
    if not agent_id or ctx is None:
        return None
    tab_label = params.get("_tab_label") or params.get("tab_label")
    rows = []
    finder = getattr(ctx, "list_open_tabs", None)
    if callable(finder):
        try:
            rows = finder(agent_id, max_tabs=_MAX_TABS) or []
        except Exception:
            rows = []
    for tab in rows:
        app_id = _field(tab, "app_id", "") or ""
        if app_id != _APP_ID:
            continue
        label = _field(tab, "tab_label")
        if tab_label and label not in (None, tab_label):
            continue
        raw_params = _field(tab, "params")
        if isinstance(raw_params, str):
            try:
                raw_params = json.loads(raw_params) or {}
            except (ValueError, TypeError):
                raw_params = {}
        if isinstance(raw_params, dict):
            found = _parse_state(raw_params.get("state_json"))
            if found is not None:
                return found
    return None


def _state_json(state: dict) -> str:
    out, _, _ = truncate_text(json.dumps(state, ensure_ascii=False,
                                         separators=(",", ":")),
                             max_chars=8_000, marker="...")
    return out


_STATE_OBJECT_BUDGET = 8_000


def _state_object(state: dict) -> tuple:
    """Return (capped_state_dict, truncated_flag) for tab params (issue #561).

    Tab params must stay valid JSON, so the module/docstring/import lists are
    trimmed field-wise instead of suffixing a prose marker onto a string.
    """
    obj = {k: v for k, v in (state or {}).items() if not str(k).startswith("_")}
    truncated = False
    for key in ("modules", "dirs", "entry_points", "layers", "skipped"):
        blob = json.dumps(obj.get(key, []), ensure_ascii=False, separators=(",", ":"))
        while len(blob) > _STATE_OBJECT_BUDGET // 4 and isinstance(obj.get(key), list) and obj[key]:
            obj[key] = obj[key][:-1]
            truncated = True
            blob = json.dumps(obj.get(key, []), ensure_ascii=False, separators=(",", ":"))
    return obj, truncated


# --------------------------------------------------------------------------- #
# result builders                                                             #
# --------------------------------------------------------------------------- #
def _empty_result(op: str = "map") -> dict:
    return {
        "success": True, "op": op, "root": "",
        "file_count": 0, "dir_count": 0, "module_count": 0, "entry_point_count": 0,
        "modules": [], "dirs": [], "entry_points": [], "layers": [], "skipped": [],
        "clean": False, "outline_hint": "", "read_hint": "", "impact_hint": "",
        "truncated": False,
    }


def _fail(error: str, op: str = "map") -> dict:
    out = _empty_result(op)
    out["success"] = False
    out["error"] = str(error)
    out["past_action_summary"] = f"repo_map failed: {error}"
    return out


def _run_map(params: dict, cfg: dict, max_files: int, max_dirs: int, max_chars: int) -> dict:
    includes = _parse_globs(
        params.get("include_globs", cfg.get("include_globs", "*.py"))) or ["*.py"]
    excludes = _parse_globs(params.get("exclude_globs", cfg.get("exclude_globs", "")))

    inline_raw = params.get("sources_json", cfg.get("sources_json", ""))
    inline_provided = inline_raw not in (None, "", [], {})
    if inline_provided:
        sources, skipped, truncated, error = _load_inline(inline_raw, max_files)
        root = "<inline>"
        if error:
            return _fail(error)
    else:
        sources, skipped, truncated, root, error = _load_disk(
            params, cfg, includes, excludes, max_files)
        if error:
            return _fail(error)

    if not sources:
        return _fail("empty tree: no .py source matched (pass sources_json or working_dir)")

    modules: list[dict] = []
    entries: list[dict] = []
    for src in sources:
        module, mod_entries, skip_rows = _parse_module(src, max_chars)
        skipped.extend(skip_rows)
        if module is not None:
            modules.append(module)
            entries.extend(mod_entries)

    if not modules:
        out = _fail("no module could be parsed (all sources failed to parse)")
        out["skipped"] = skipped[:20]
        out["truncated"] = truncated
        return out

    layers = _classify_and_layers(modules, max_chars)
    dirs, dir_count = _build_dirs(modules, max_dirs, max_chars)
    modules = _rank_modules(modules)
    modules = modules[:max_files]
    entries = entries[:_MAX_ENTRIES]

    clean = (not skipped) and bool(modules)
    outline_hint, read_hint, impact_hint = _hints(modules, entries)

    for m in modules:
        m.pop("_abspath", None)
        m.pop("_main_symbol", None)
        m.pop("_has_entry", None)

    summary = (
        f"repo_map: files={len(modules)} dirs={dir_count} "
        f"entries={len(entries)} clean={'yes' if clean else 'no'}"
        + (" (truncated)" if truncated else "")
    )
    return {
        "success": True, "op": "map", "root": _clean(root, max_chars),
        "file_count": len(sources), "dir_count": dir_count,
        "module_count": len(modules), "entry_point_count": len(entries),
        "modules": modules, "dirs": dirs, "entry_points": entries,
        "layers": layers, "skipped": skipped[:20],
        "clean": clean, "outline_hint": outline_hint, "read_hint": read_hint,
        "impact_hint": impact_hint, "truncated": truncated,
        "past_action_summary": summary,
    }


# --------------------------------------------------------------------------- #
# interface + handler                                                         #
# --------------------------------------------------------------------------- #
def generate_repo_map_interface(params: dict, tab_label: Optional[str] = None,
                                result: Optional[dict] = None) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("sources_json"):
        request_lines.append("  Source: inline sources_json")
    elif params.get("working_dir"):
        request_lines.append(f"  Dir: {_clean(params['working_dir'], 120)}")

    def success_lines(res: dict):
        lines = [
            f"  Files: {res.get('file_count', 0)}  Dirs: {res.get('dir_count', 0)}  "
            f"Modules: {res.get('module_count', 0)}  "
            f"Entries: {res.get('entry_point_count', 0)}  "
            f"Clean: {str(bool(res.get('clean'))).lower()}",
        ]
        rows: list[str] = []
        for m in res.get("modules", []):
            defs = ",".join(m.get("defs", [])[:3]) or "-"
            rows.append(
                f"{m.get('path', '')} [{m.get('role', '')}] "
                f"{defs}/{len(m.get('classes', []))} "
                f"loc={m.get('loc', 0)} layer={m.get('layer', 0)}")
        dirs = res.get("dirs", [])
        if dirs:
            brief = "; ".join(
                f"{d.get('dir', '')} ({d.get('files', 0)}f/{d.get('loc', 0)}l "
                f"{d.get('dominant_role', '')})" for d in dirs[:4])
            rows.append("Dirs: " + brief)
        for e in res.get("entry_points", []):
            rows.append(f"Entry: {e.get('path', '')} {e.get('kind', '')} "
                        f"{e.get('symbol', '')}")
        for lay in res.get("layers", [])[:4]:
            rows.append(f"Layer: {lay.get('module', '')} depth={lay.get('depth', 0)} "
                        f"<- {','.join(lay.get('depends_on', [])[:2])}")
        for s in res.get("skipped", []):
            rows.append(f"skip: {s.get('path', '')} ({s.get('reason', '')})")
        if res.get("outline_hint"):
            rows.append("Next: " + str(res["outline_hint"]))
        if res.get("read_hint"):
            rows.append("Focus: " + str(res["read_hint"]))
        if res.get("impact_hint"):
            rows.append("Impact: " + str(res["impact_hint"]))
        body, pre_trunc, _, _ = truncate_lines(
            "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS)
        lines.extend("  " + line for line in body.splitlines())
        if pre_trunc or res.get("truncated"):
            lines.append("  (capped: files/dirs/rows/chars)")
        return lines

    return build_interface(_APP_ID, tab_label, request_lines, result,
                           success_lines, _EMPTY_HINT)


class RepoMapHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_repo_map_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or cfg.get("op") or "map").strip().lower()
        if op not in _VALID_OPS:
            result = _fail(f"unknown op: {op} (want {'|'.join(_VALID_OPS)})", op)
        elif op == "clear":
            result = _empty_result("clear")
            result["past_action_summary"] = "repo_map: cleared"
        else:
            max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 30)),
                                    30, 1, _MAX_FILES_CAP)
            max_dirs = _coerce_int(params.get("max_dirs", cfg.get("max_dirs", 12)),
                                   12, 1, _MAX_DIRS_CAP)
            max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 200)),
                                    200, 1, _MAX_CHARS_CAP)
            transplanted = _state_from(params, self)
            inline_raw = params.get("sources_json", cfg.get("sources_json", ""))
            explicit_wd = params.get("working_dir")
            if transplanted is not None and inline_raw in (None, "", [], {}) and not explicit_wd:
                result = dict(transplanted)
                result["op"] = "map"
                result["past_action_summary"] = (
                    f"repo_map: transplanted stored map -> "
                    f"files={result.get('module_count', 0)}")
            else:
                try:
                    result = _run_map(params, cfg, max_files, max_dirs, max_chars)
                except Exception as exc:
                    result = _fail(str(exc), op)

        result["agent_id"] = str(params.get("agent_id") or "")
        result["state_json"] = _state_json(result)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            # Tab is authoritative; tab-less/offline callers still get state_json.
            result.pop("state_json", None)
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            state_obj, state_truncated = _state_object(result)
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "state_json": state_obj,
                    "state_truncated": state_truncated,
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"repo_map failed: {result.get('error', 'unknown error')}"
        return (
            f"repo_map: {result.get('op', 'map')} -> "
            f"files={result.get('file_count', 0)} modules={result.get('module_count', 0)} "
            f"entries={result.get('entry_point_count', 0)} "
            f"clean={str(bool(result.get('clean'))).lower()}"
        )
