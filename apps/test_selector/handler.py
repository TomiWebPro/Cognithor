"""test_selector — read-only, deterministic change-to-test mapper.

Given a list of changed source paths (e.g. ``git diff --name-only`` output)
and a path-guarded working dir, scan for test files and map each changed source
to candidate tests by (a) naming convention, (b) same-directory placement and
(c) import / module-stem references found inside the test file. Emits capped
rows with reasons, a ready-to-paste pytest command and an unmapped-sources list
so gaps are visible. Executes nothing: the agent runs the selected tests via
``terminal``/``python_sandbox`` and feeds output to ``test_report``.

Stateless: the result is echoed into this app's own tab via ``_update_tabs``.
No I/O beyond guarded reads, no writes/network/execution, no cross-app imports.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, preview_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "test_selector"
_DEFAULT_PATTERNS = ["test_*.py", "*_test.py"]
_TEST_DIRS = {"tests", "spec", "test", "specs"}
# #221: local stand-in for gate-owned apps/_lib/scan.py::collect_source_paths.
# Canonical exclude set plus this app's hidden-dir filter; gate owns the shared
# copy (see proposals/_lib-requests.md).
_EXCLUDE_DIRS = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".tox", "dist", "build",
}
_MAX_FILE_BYTES = 512 * 1024
_MAX_TOTAL_BYTES = 8 * 1024 * 1024
_MAX_FILES_CAP = 500
_MAX_TESTS_PER_SOURCE_CAP = 20
_MAX_CHARS_CAP = 2000
_MAX_ROWS_CAP = 100
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = 'Not executed yet. Execute with {"paths": ["myapp/calc.py"]}.'
_WORD_TMPL = r"(?<![A-Za-z0-9_]){s}(?![A-Za-z0-9_])"


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    return str(value).strip()[:max_chars]


def _as_bool(value, default: bool = False) -> bool:
    """Canonical local stand-in for apps._lib.params.as_bool (issue #181).

    Gate owns ``apps/_lib/``; delete this copy when the shared helper lands.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if not s:
            return default
        return s in ("1", "true", "yes", "y", "on")
    return bool(value)


def _parse_list(value) -> list[str]:
    """Paths/patterns may arrive as a JSON list string or a comma list."""
    if value is None:
        return []
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                loaded = json.loads(s)
                if isinstance(loaded, (list, tuple)):
                    return [str(x).strip() for x in loaded if str(x).strip()]
            except Exception:
                pass
        return [p.strip() for p in s.replace("\n", ",").split(",") if p.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(x).strip() for x in value if str(x).strip()]
    return [str(value).strip()]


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


# #167: local stand-in for apps/_lib/fs.py::display_path (gate owns _lib/).
# Both live copies share this core; see proposals/_lib-requests.md for the
# shared-helper request. POSIX separators, basename fallback outside `base`
# (adopted here — the previous form leaked `../../...` into the interface).
def _display_path_core(path: str, base: str) -> str:
    try:
        rel = os.path.relpath(path, base)
    except ValueError:
        return os.path.basename(path)
    return rel.replace("\\", "/") if not rel.startswith("..") else os.path.basename(path)


def _display_path(path: str, base: str) -> str:
    return _display_path_core(path, base)


def _read_source(fp: str, byte_cap: int):
    """Return (text or None, truncated, skip_reason)."""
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


def _references_stem(text: str, stem: str) -> bool:
    """True when test text imports/refers to the source module stem."""
    if not stem:
        return False
    word = re.compile(_WORD_TMPL.format(s=re.escape(stem)))
    for line in text.splitlines():
        stripped = line.strip()
        if (stripped.startswith("import ") or stripped.startswith("from ")) \
                and word.search(stripped):
            return True
        for quoted in re.findall(r"['\"]([^'\"]+)['\"]", line):
            if word.search(quoted):
                return True
    return False


def _scan_tests(base: str, patterns: list[str], max_files: int) -> tuple[list[str], bool]:
    """Walk the guarded base and collect capped candidate test files."""
    found: list[str] = []
    real_base = os.path.realpath(base)
    for dirpath, dirnames, filenames in os.walk(base, topdown=True, followlinks=False):
        dirnames[:] = sorted(
            (d for d in dirnames if d not in _EXCLUDE_DIRS and not d.startswith(".")),
            key=str.lower,
        )
        for name in sorted(filenames, key=str.lower):
            if not name.endswith(".py"):
                continue
            fp = os.path.join(dirpath, name)
            if not _within(os.path.realpath(fp), real_base):
                continue
            rel = _display_path(fp, base)
            parts = rel.split("/")[:-1]
            under_test_dir = any(p.lower() in _TEST_DIRS for p in parts)
            if not (under_test_dir or any(fnmatch.fnmatch(name, p) for p in patterns)):
                continue
            found.append(fp)
            if len(found) > max_files:
                return found[:max_files], True
    return found, False


def _fail(error: str, op: str = "map") -> dict:
    return failure_result("test_selector", error,
                          defaults={"op": op, "tests": [], "test_paths": [], "command_hint": "", "unmapped_sources": [], "source_count": 0, "test_count": 0},
                          summary=f"test_selector failed: {error}")


def _cleared() -> dict:
    return {
        "success": True, "op": "clear", "tests": [], "test_paths": [],
        "command_hint": "", "unmapped_sources": [], "source_count": 0,
        "test_count": 0, "truncated": False,
        "past_action_summary": "test_selector: cleared",
    }


def execute_test_selector(params: dict, cfg: dict,
                          handler: Optional[AppHandler] = None) -> dict:
    op = str(params.get("op") or "map").strip().lower()
    if op not in ("map", "scan", "clear"):
        op = "map"
    if op == "clear":
        return _cleared()

    max_files = _coerce_int(
        params.get("max_files", cfg.get("max_files", 200)), 200, 1, _MAX_FILES_CAP)
    max_per = _coerce_int(
        params.get("max_tests_per_source", cfg.get("max_tests_per_source", 8)),
        8, 1, _MAX_TESTS_PER_SOURCE_CAP)
    max_chars = _coerce_int(
        params.get("max_chars", cfg.get("max_chars", 600)), 600, 1, _MAX_CHARS_CAP)
    import_hints = _as_bool(
        params.get("import_hints", cfg.get("import_hints", True)), True)
    patterns = _parse_list(
        params.get("patterns", cfg.get("patterns", _DEFAULT_PATTERNS))) or _DEFAULT_PATTERNS
    base_raw = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."

    try:
        base = resolve_fs_path(
            base_raw, app_config=cfg, default=".", must_exist=True, expect="dir")
    except Exception as exc:  # path-guard denial / missing base -> clean failure
        out = path_error_result(exc, base_raw)
        out.update(_fail(out.get("error", str(exc)), op))
        out["success"] = False
        return out

    tests, truncated = _scan_tests(base, patterns, max_files)

    # Read candidate tests (capped) for import/module-stem hints.
    test_info: list[tuple[str, str]] = []
    total_bytes = 0
    for fp in tests:
        disp = _display_path(fp, base)
        if not import_hints:
            test_info.append((disp, ""))
            continue
        text, file_trunc, _ = _read_source(fp, _MAX_FILE_BYTES)
        truncated = truncated or file_trunc
        if text is None:
            test_info.append((disp, ""))
            continue
        total_bytes += len(text)
        if total_bytes > _MAX_TOTAL_BYTES:
            truncated = True
            test_info.append((disp, ""))
            continue
        test_info.append((disp, text))

    # Resolve changed sources (anchored at base, path-guarded). Missing files
    # are fine — deleted/renamed sources still map by stem.
    srcs: list[dict] = []
    if op == "map":
        paths = _parse_list(params.get("paths", cfg.get("paths", [])))
        if not paths:
            return _fail("no changed paths supplied (pass 'paths' or use op=scan)", op)
        for rp in paths:
            rp = _clean_str(rp, max_chars)
            if not rp:
                continue
            candidate = rp if os.path.isabs(rp) else os.path.join(base, rp)
            try:
                resolved = resolve_fs_path(
                    candidate, app_config=cfg, default=base, must_exist=False)
            except Exception as exc:  # path-guard denial -> clean failure
                out = path_error_result(exc, rp)
                out.update(_fail(out.get("error", str(exc)), op))
                out["success"] = False
                return out
            disp = _display_path(resolved, base)
            stem = os.path.splitext(os.path.basename(disp))[0]
            srcs.append({"disp": disp, "stem": stem, "dir": os.path.dirname(disp)})

    by_test: dict[str, dict] = {}
    for src in srcs:
        matched = 0
        for tpath, ttext in test_info:
            tname = os.path.basename(tpath)
            by_name = tname in ("test_" + src["stem"] + ".py",
                                src["stem"] + "_test.py")
            by_import = import_hints and _references_stem(ttext, src["stem"])
            # Same-directory placement is supporting evidence only: it must not
            # map every source in a directory to every test there on its own.
            if not (by_name or by_import):
                continue
            reasons: list[str] = []
            if by_name:
                reasons.append("name")
            if by_import:
                reasons.append("import")
            if os.path.dirname(tpath) == src["dir"]:
                reasons.append("placement")
            rec = by_test.setdefault(tpath, {"reasons": [], "sources": []})
            for r in reasons:
                if r not in rec["reasons"]:
                    rec["reasons"].append(r)
            if src["disp"] not in rec["sources"]:
                rec["sources"].append(src["disp"])
            matched += 1
            if matched >= max_per:
                truncated = True
                break

    if op == "scan":
        rows = [{"path": p, "reasons": [], "sources": []}
                for p in sorted(t[0] for t in test_info)]
    else:
        rows = [
            {"path": p, "reasons": rec["reasons"], "sources": rec["sources"]}
            for p, rec in sorted(by_test.items())
        ]

    if len(rows) > _MAX_ROWS_CAP:
        truncated = True
        rows = rows[:_MAX_ROWS_CAP]

    test_paths = [r["path"] for r in rows]
    mapped_sources = {s for r in rows for s in r["sources"]}
    unmapped = [s["disp"] for s in srcs if s["disp"] not in mapped_sources]

    command = "python -m pytest -q " + " ".join(test_paths) if test_paths else ""
    if command:
        command, cmd_trunc, _ = truncate_text(command, max_chars=max_chars, marker="...")
        truncated = truncated or cmd_trunc

    return {
        "success": True, "op": op,
        "tests": rows, "test_paths": test_paths,
        "command_hint": command,
        "unmapped_sources": unmapped,
        "source_count": len(srcs), "test_count": len(test_paths),
        "truncated": truncated,
        "past_action_summary": mark_truncated(
            f"test_selector: sources={len(srcs)} tests={len(test_paths)} "
            f"unmapped={len(unmapped)}",
            truncated
        ),
    }


def generate_test_selector_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    request_lines: list[str] = []
    if params.get("paths"):
        # Issue #470: cap the display; execute keeps the full value.
        shown = truncate_text(", ".join(_parse_list(params["paths"])[:6]), max_chars=200, marker="...")[0]
        request_lines.append(f"  Paths: {shown}")
    if params.get("working_dir"):
        request_lines.append(f"  Dir: {truncate_text(params['working_dir'], max_chars=200, marker='...')[0]}")

    def success_lines(res: dict):
        lines = [
            f"  Sources: {res.get('source_count', 0)}  "
            f"Tests: {res.get('test_count', 0)}  "
            f"Unmapped: {len(res.get('unmapped_sources', []))}",
        ]
        # Issue #567: cap seeded rows before building lines.
        row_lines = [
            f"{r.get('path', '')} <- {','.join(r.get('sources', [])) or '-'} "
            f"[{','.join(r.get('reasons', []))}]"
            for r in (res.get("tests", []) or [])[:20]
        ]
        row_lines += ["unmapped: " + p for p in (res.get("unmapped_sources", []) or [])[:20]]
        if res.get("command_hint"):
            row_lines.append("Run: " + res["command_hint"])
        if row_lines:
            lines.extend(preview_lines(row_lines, max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
                         blank=True, marker="  ... (rows truncated)"))
        if res.get("truncated"):
            lines.append("  (capped: files/tests/paths/chars)")
        return lines

    rendered = build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )
    # Issue #470: final backstop so no other field can bypass the caps.
    out, _, _, _ = truncate_lines(rendered, max_lines=50, max_chars=8000)
    return out


class TestSelectorHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_test_selector_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_test_selector(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "paths": params.get("paths", []),
                    "working_dir": params.get("working_dir", ""),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "test_selector", (
            f"test_selector: sources={result.get('source_count', 0)} "
            f"tests={result.get('test_count', 0)} "
            f"unmapped={len(result.get('unmapped_sources', []))}"
        ))
