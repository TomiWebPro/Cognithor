from __future__ import annotations

import ast
import os
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, preview_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "code_outline"
_MODES = {"outline", "imports", "importers"}
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_SIGNATURE_CHARS = 120
_MAX_FILES = 300
_MAX_SYMBOLS = 200
_MAX_IMPORTS = 200
_INTERFACE_MAX_LINES = 40
_INTERFACE_MAX_CHARS = 4_000
_BINARY_SNIFF_BYTES = 8192

# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# Canonical set + this app's __pypackages__ extra; gate owns the shared copy
# (see proposals/_lib-requests.md) and must keep that extra via an argument.
_DEFAULT_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", "__pypackages__", ".mypy_cache", ".tox", "dist", "build",
}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


# #166: local stand-in for apps/_lib/params.py::split_list(as_set=True)
# (gate owns _lib/). All four live copies share this one core; thin wrappers
# preserve each call site's return type (set here, list in api_diff/
# test_coverage_map). See proposals/_lib-requests.md for the request.
def _split_names_core(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        parts = [p.strip() for p in value.replace("\n", ",").split(",")]
    elif isinstance(value, (list, tuple, set)):
        parts = [str(p).strip() for p in value]
    else:
        parts = [str(value).strip()]
    return [p for p in parts if p]


def _split_names(value) -> set[str]:
    return set(_split_names_core(value))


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


def _within(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([path, root]) == root
    except Exception:
        return False


def _fail(error: str, mode: str = "") -> dict:
    return failure_result("code_outline", error,
                          defaults={"mode": mode, "symbols": [], "imports": [], "importers": [], "files_scanned": 0},
                          summary=f"code_outline failed: {error}")


def _unparse(node) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return getattr(node, "id", None) or getattr(node, "attr", "") or ""


def _signature(node) -> str:
    """Compact `arg: ann=default, ...` signature for a function/method."""
    args = node.args
    parts: list[str] = []
    posonly = list(getattr(args, "posonlyargs", []))
    all_pos = posonly + list(args.args)
    defaults = list(args.defaults)
    first_default = len(all_pos) - len(defaults)
    for idx, arg in enumerate(all_pos):
        piece = arg.arg
        ann = _unparse(arg.annotation) if arg.annotation is not None else ""
        if ann:
            piece += ": " + ann
        if idx >= first_default and (idx - first_default) < len(defaults):
            piece += "=" + _unparse(defaults[idx - first_default])
        parts.append(piece)
    if args.vararg:
        parts.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        parts.append("*")
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        piece = arg.arg
        ann = _unparse(arg.annotation) if arg.annotation is not None else ""
        if ann:
            piece += ": " + ann
        if default is not None:
            piece += "=" + _unparse(default)
        parts.append(piece)
    if args.kwarg:
        parts.append("**" + args.kwarg.arg)
    sig = ", ".join(parts)
    capped, _, _ = truncate_text(sig, max_chars=_MAX_SIGNATURE_CHARS, marker="...")
    return capped


def _walk_symbols(node, stack: list[str], relpath: str, rows: list[dict]) -> None:
    """Emit top-level classes/functions and their methods with dotted names."""
    for child in getattr(node, "body", []):
        if isinstance(child, ast.ClassDef):
            rows.append({
                "file": relpath,
                "line": getattr(child, "lineno", 0),
                "kind": "class",
                "name": child.name,
                "signature": "",
            })
            _walk_symbols(child, stack + [child.name], relpath, rows)
        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            prefix = ".".join(stack)
            name = f"{prefix}.{child.name}" if prefix else child.name
            rows.append({
                "file": relpath,
                "line": getattr(child, "lineno", 0),
                "kind": "method" if stack else "func",
                "name": name,
                "signature": _signature(child),
            })
            _walk_symbols(child, stack, relpath, rows)


def _collect_symbols(tree, relpath: str) -> list[dict]:
    rows: list[dict] = []
    _walk_symbols(tree, [], relpath, rows)
    rows.sort(key=lambda r: r["line"])
    return rows


def _imports_from_tree(tree) -> list[dict]:
    """Deduped import rows from an AST (no execution)."""
    rows: list[dict] = []
    seen: set[tuple] = set()
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Import):
            for alias in node.names:
                key = ("import", alias.name, "")
                if key not in seen:
                    seen.add(key)
                    rows.append({"module": alias.name, "names": "", "line": line})
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            names = ", ".join(a.name for a in node.names)
            key = ("from", module, names)
            if key not in seen:
                seen.add(key)
                rows.append({"module": module, "names": names, "line": line})
    rows.sort(key=lambda r: r["line"])
    return rows


def _imports_from_text(text: str) -> list[dict]:
    """Line-based import scan for non-Python source (text only, no execution)."""
    rows: list[dict] = []
    seen: set[tuple] = set()
    for idx, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if line.startswith("import "):
            module = line[len("import "):].split("#", 1)[0].strip()
            names = ""
        elif line.startswith("from ") and " import " in line:
            head, tail = line[len("from "):].split(" import ", 1)
            module = head.strip()
            names = tail.split("#", 1)[0].strip().strip("()")
        else:
            continue
        if not module:
            continue
        key = (module, names)
        if key not in seen:
            seen.add(key)
            rows.append({"module": module, "names": names, "line": idx + 1})
    return rows


def _read_source(fp: str, byte_cap: int) -> tuple[Optional[str], bool]:
    """Return (utf-8 text or None, truncated). Skips binary/oversized files."""
    try:
        if os.path.getsize(fp) > byte_cap:
            return None, True
        with open(fp, "rb") as fh:
            data = fh.read(byte_cap + 1)
    except OSError:
        return None, False
    if len(data) > byte_cap:
        return None, True
    if b"\0" in data[:_BINARY_SNIFF_BYTES]:
        return None, False
    return data.decode("utf-8", errors="replace"), False


def _module_names(rows: list[dict]) -> set[str]:
    """All module tokens for a set of import rows (full dotted + last segment)."""
    names: set[str] = set()
    for row in rows:
        module = row.get("module", "")
        if not module:
            continue
        names.add(module)
        names.add(module.split(".")[-1])
    return names


def execute_code_outline(
    mode: str = "outline",
    path: str = "",
    target: str = "",
    max_files: int = 100,
    max_symbols: int = 60,
    max_imports: int = 60,
    max_file_bytes: int = 200000,
    app_config: Optional[dict] = None,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    mode = str(mode or "outline").strip().lower()
    if mode not in _MODES:
        return _fail(f"unknown mode: {mode} (want outline|imports|importers)", mode)

    base = str(cfg.get("working_dir") or ".").strip() or "."
    sym_cap = _coerce_int(max_symbols, 60, 1, _MAX_SYMBOLS)
    imp_cap = _coerce_int(max_imports, 60, 1, _MAX_IMPORTS)
    file_cap = _coerce_int(max_files, 100, 1, _MAX_FILES)
    byte_cap = _coerce_int(max_file_bytes, 200000, 1, _MAX_FILE_BYTES)
    target = str(target or "").strip()

    result = {
        "success": True,
        "mode": mode,
        "path": "",
        "symbols": [],
        "imports": [],
        "importers": [],
        "files_scanned": 0,
        "truncated": False,
    }

    # importers mode: walk a dir root, build a capped reverse-import index.
    if mode == "importers":
        raw = str(path).strip() if path else base
        candidate = raw if os.path.isabs(raw) else os.path.join(base, raw)
        try:
            root = resolve_fs_path(candidate, app_config=cfg, default=base,
                                   must_exist=True, expect="dir")
        except Exception as e:
            return path_error_result(e, raw)
        result["path"] = root

        excluded = set(_DEFAULT_EXCLUDE_DIRS) | _split_names(cfg.get("exclude_dirs"))
        importers: list[dict] = []
        seen: set[tuple] = set()
        files_scanned = 0
        total_bytes = 0
        truncated = False
        stop = False

        for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
            if stop:
                break
            dirnames[:] = sorted((d for d in dirnames if d not in excluded), key=str.lower)
            for name in sorted(filenames, key=str.lower):
                if stop:
                    break
                if not name.endswith(".py"):
                    continue
                if files_scanned >= file_cap:
                    truncated = True
                    stop = True
                    break
                fp = os.path.join(dirpath, name)
                if not _within(os.path.realpath(fp), root):
                    continue
                files_scanned += 1
                text, file_trunc = _read_source(fp, byte_cap)
                truncated = truncated or file_trunc
                if text is None:
                    continue
                total_bytes += len(text)
                if total_bytes > _MAX_TOTAL_BYTES:
                    truncated = True
                    stop = True
                    break
                try:
                    tree = ast.parse(text)
                except SyntaxError:
                    continue
                for imp in _imports_from_tree(tree):
                    modules = {imp["module"]} if imp["module"] else set()
                    modules |= {n.strip() for n in imp["names"].split(",") if n.strip()}
                    matched = [m for m in modules
                               if m and (not target or m == target or m.split(".")[-1] == target)]
                    if not matched:
                        continue
                    relpath = os.path.relpath(fp, root)
                    for module in matched:
                        key = (relpath, imp["line"], module)
                        if key in seen:
                            continue
                        seen.add(key)
                        if len(importers) < imp_cap:
                            importers.append({"file": relpath, "line": imp["line"], "module": module})
                        else:
                            truncated = True
                            stop = True
                            break
                    if stop:
                        break
            if stop:
                break

        importers.sort(key=lambda r: (r["file"], r["line"]))
        result.update(importers=importers, files_scanned=files_scanned, truncated=truncated)
        count = len(importers)
        result["past_action_summary"] = mark_truncated(
            f"code_outline: importers {target or '*'} -> {count} rows "
            f"in {files_scanned} files", truncated
        )
        return result

    # outline / imports mode: single guarded file.
    raw = str(path).strip()
    if not raw:
        return _fail("path (file) is required for outline/imports", mode)
    candidate = raw if os.path.isabs(raw) else os.path.join(base, raw)
    try:
        fp = resolve_fs_path(candidate, app_config=cfg, default=base,
                             must_exist=True, expect="file")
    except Exception as e:
        return path_error_result(e, raw)
    result["path"] = fp

    text, file_trunc = _read_source(fp, byte_cap)
    if text is None:
        return _fail("file is binary, oversized, or unreadable", mode)
    relpath = os.path.basename(fp)

    is_py = fp.endswith(".py")
    tree = None
    if is_py:
        try:
            tree = ast.parse(text)  # parse only — never execute
        except SyntaxError as e:
            return _fail(f"syntax error: {e.msg} (line {e.lineno})", mode)

    if mode == "outline":
        if tree is None:
            result["past_action_summary"] = (
                f"code_outline: outline {relpath} -> 0 rows (AST outline is Python-only)"
            )
            return result
        all_rows = _collect_symbols(tree, relpath)
        truncated = file_trunc or len(all_rows) > sym_cap
        rows = all_rows[:sym_cap]
        result.update(symbols=rows, truncated=truncated)
        result["past_action_summary"] = mark_truncated(
            f"code_outline: outline {relpath} -> {len(rows)} symbols",
            truncated,
        )
        return result

    # mode == "imports"
    all_rows = _imports_from_tree(tree) if tree is not None else _imports_from_text(text)
    truncated = file_trunc or len(all_rows) > imp_cap
    rows = all_rows[:imp_cap]
    result.update(imports=rows, truncated=truncated)
    result["past_action_summary"] = mark_truncated(
        f"code_outline: imports {relpath} -> {len(rows)} imports",
        truncated
    )
    return result


def generate_code_outline_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    mode = params.get("mode") or (result or {}).get("mode", "outline")
    path = params.get("path") or (result or {}).get("path", "")
    target = params.get("target") or ""
    # Issue #538: mode is model-seeded — cap the display.
    request_lines = [f"  Mode: {truncate_text(str(mode), max_chars=200, marker='...')[0]}"]
    if path:
        # Issue #473: cap the display; execute keeps the full value.
        request_lines.append(f"  Path: {truncate_text(str(path), max_chars=200, marker='...')[0]}")
    if target:
        request_lines.append(f"  Target: {truncate_text(str(target), max_chars=200, marker='...')[0]}")

    def success_lines(res: dict):
        mode_run = res.get("mode", "")
        if mode_run == "outline":
            rows = res.get("symbols", [])
            lines = [f"  Symbols: {len(rows)}"]
            shown = [
                f"{r.get('file', '')}:{r.get('line', '')}: {r.get('kind', '')} "
                f"{r.get('name', '')}({r.get('signature', '')})"
                for r in rows
            ]
        elif mode_run == "imports":
            rows = res.get("imports", [])
            lines = [f"  Imports: {len(rows)}"]
            shown = [
                f"{r.get('module', '')}" + (f" ({r.get('names', '')})" if r.get("names") else "")
                for r in rows
            ]
        else:
            rows = res.get("importers", [])
            lines = [
                f"  Importers: {len(rows)} in {res.get('files_scanned', 0)} files",
            ]
            shown = [
                f"{r.get('file', '')}:{r.get('line', '')}: imports {r.get('module', '')}"
                for r in rows
            ]
        if res.get("truncated"):
            lines.append("  (capped: files/symbols/imports/bytes)")
        lines.append("")
        if not shown:
            lines.append("  (no rows)")
            return lines
        preview, pre_trunc, _, _ = truncate_lines(
            "\n".join(shown[:8]),
            max_lines=8,
            max_chars=_INTERFACE_MAX_CHARS,
        )
        lines.extend("  " + line for line in preview.splitlines())
        if len(shown) > 8 or pre_trunc:
            lines.append(f"  ... ({len(shown) - 8 if len(shown) > 8 else 0} more rows in execute result — raise max_symbols/max_imports/max_files)")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"mode": "outline", "path": "apps/foo/handler.py"}.',
    )
    # Issue #538: final guard like the sibling scanners.
    out, _, _, _ = truncate_lines(rendered, max_lines=50, max_chars=8000)
    return out


class CodeOutlineHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_code_outline_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        app_config = _app_config_from(params, self)
        result = execute_code_outline(
            mode=params.get("mode", "outline"),
            path=params.get("path", ""),
            target=params.get("target", ""),
            max_files=params.get("max_files", 100),
            max_symbols=params.get("max_symbols", 60),
            max_imports=params.get("max_imports", 60),
            max_file_bytes=params.get("max_file_bytes", 200000),
            app_config=app_config,
        )

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["mode"] = result.get("mode", params.get("mode", "outline"))
            result["_update_tabs"] = [
                {
                    "app_id": _APP_ID,
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "code_outline", (
            f"code_outline: {result.get('mode', '')} {result.get('path', '')} -> "
            f"{len(result.get('symbols', result.get('imports', result.get('importers', []))))} rows"
            + (" (truncated)" if result.get("truncated") else "")
        ))
