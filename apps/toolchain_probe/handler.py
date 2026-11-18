"""toolchain_probe — read-only, deterministic project toolchain discoverer.

Scans a capped set of known project config files (or an inline
``configs_json`` offline path) for canonical test/lint/typecheck/build commands
via fixed extraction tables and a documented confidence priority. Emits a
per-task command map, an unknown-gap list, and ready-to-paste terminal /
change_scorecard / test_selector params. Reads configuration text only — it
never runs a shell command, imports another app, writes files or touches the
network.

Stateless: the result is echoed into this app's own tab via ``_update_tabs``.
No I/O beyond guarded reads, no writes/network/execution, no cross-app imports.
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "toolchain_probe"
_TASKS = ("test", "lint", "typecheck", "build")

# Recognition order = tie-break order for equal-confidence matches.
_CONFIG_NAMES = (
    "pyproject.toml", "setup.cfg", "tox.ini", "pytest.ini",
    "Makefile", "mypy.ini", ".flake8", "ruff.toml", "package.json",
)
_CI_DIR = os.path.join(".github", "workflows")
_CI_SUFFIXES = (".yml", ".yaml")

# Documented confidence priority: native config > Makefile > CI > package.json
# > convention. Labels are coarse; the rank is fine-grained for tie-breaks.
_CONF_LABEL = {
    "native": "high", "makefile": "medium", "ci": "medium",
    "package": "low", "convention": "convention",
}
_CAT_RANK = {"native": 5, "makefile": 4, "ci": 3, "package": 2, "convention": 1}
_CONVENTION = {
    "test": "pytest",
    "lint": "ruff check .",
    "typecheck": "mypy .",
    "build": "python -m build",
}

_MAX_FILE_BYTES = 256 * 1024
_MAX_FILES_CAP = 40
_MAX_CHARS_CAP = 400
_MAX_UNKNOWN_CAP = 10
_INTERFACE_LINES = 50
_INTERFACE_CHARS = 4_000
_EMPTY_HINT = (
    'Not executed yet. Execute with {"configs_json":['
    '{"path":"Makefile","text":"test: pytest -q"}]} or {"working_dir":"..."}.'
)


# --------------------------------------------------------------------------- #
# small coercion helpers                                                      #
# --------------------------------------------------------------------------- #
def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _as_bool(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    return str(value).strip()[:max_chars]


def _parse_tasks(value) -> list[str]:
    """Comma/newline list or a JSON list string; unknown tasks are dropped."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        raw = [str(x).strip().lower() for x in value]
    else:
        s = str(value).strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                loaded = json.loads(s)
                raw = ([str(x).strip().lower() for x in loaded]
                       if isinstance(loaded, (list, tuple)) else s.split(","))
            except Exception:
                raw = s.split(",")
        else:
            raw = s.replace("\n", ",").split(",")
    out: list[str] = []
    for t in raw:
        t = str(t).strip().lower()
        if t in _TASKS and t not in out:
            out.append(t)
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


# --------------------------------------------------------------------------- #
# config-text parsing helpers                                                 #
# --------------------------------------------------------------------------- #
def _has_section(text: str, header: str) -> bool:
    return any(line.strip() == header for line in text.splitlines())


def _named_section(text: str, header: str) -> list[str]:
    out: list[str] = []
    active = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            active = (s == header)
            continue
        if active:
            out.append(line.rstrip())
    return out


def _key_value(lines, keys) -> str:
    for line in lines:
        m = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*[=:]\s*(.+?)\s*$", line)
        if m and m.group(1).lower() in keys:
            return m.group(2).strip()
    return ""


def _clean_command(raw, max_chars: int) -> str:
    s = str(raw).strip()
    if s.startswith("[") and s.endswith("]"):  # TOML array of option strings
        inner = s[1:-1]
        parts = re.findall(r'"([^"]*)"|\'([^\']*)\'|([^\s,]+)', inner)
        s = " ".join(next((p for p in tup if p), "") for tup in parts)
    elif len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        s = s[1:-1]  # strip one pair of wrapping quotes only
    s = re.sub(r"\s+", " ", s).strip()
    s, _, _ = truncate_text(s, max_chars=max_chars, marker="...")
    return s


def _match(task, command, category, source, reason, source_path, max_chars) -> dict:
    cmd, _, _ = truncate_text(command, max_chars=max_chars, marker="...")
    why, _, _ = truncate_text(reason, max_chars=max_chars, marker="...")
    return {
        "task": task,
        "command": cmd,
        "source": source,
        "confidence": _CONF_LABEL[category],
        "reason": why,
        "source_path": source_path,
        "_category": category,
    }


# --------------------------------------------------------------------------- #
# fixed extraction tables                                                     #
# --------------------------------------------------------------------------- #
def _extract_pyproject(text, path, max_chars) -> list[dict]:
    matches: list[dict] = []
    addopts = _key_value(_named_section(text, "[tool.pytest.ini_options]"), {"addopts"})
    if addopts:
        opts = _clean_command(addopts, max_chars)
        matches.append(_match(
            "test", ("pytest " + opts) if opts else "pytest", "native",
            "pyproject.toml", "pyproject.toml [tool.pytest.ini_options] addopts",
            path, max_chars,
        ))
    for section, task, cmd in (
        ("[tool.ruff]", "lint", "ruff check ."),
        ("[tool.mypy]", "typecheck", "mypy ."),
    ):
        if _has_section(text, section):
            matches.append(_match(
                task, cmd, "native", "pyproject.toml",
                "pyproject.toml " + section, path, max_chars,
            ))
    if _has_section(text, "[build-system]"):
        matches.append(_match(
            "build", "python -m build", "native", "pyproject.toml",
            "pyproject.toml [build-system]", path, max_chars,
        ))
    return matches


def _extract_ini(text, path, filename, max_chars) -> list[dict]:
    matches: list[dict] = []
    if filename in ("setup.cfg", "pytest.ini"):
        header = "[tool:pytest]" if filename == "setup.cfg" else "[pytest]"
        addopts = _key_value(_named_section(text, header), {"addopts"})
        if addopts:
            opts = _clean_command(addopts, max_chars)
            matches.append(_match(
                "test", ("pytest " + opts) if opts else "pytest", "native",
                filename, f"{filename} {header} addopts", path, max_chars,
            ))
    if filename == "tox.ini":
        for header in re.findall(r"^\s*\[testenv(?::[^\]]+)?\]", text, re.M):
            cmd = _key_value(_named_section(text, header.strip()), {"commands"})
            if cmd:
                matches.append(_match(
                    "test", _clean_command(cmd, max_chars), "native",
                    filename, f"{filename} {header.strip()} commands", path, max_chars,
                ))
                break
    return matches


def _extract_makefile(text, path, max_chars) -> list[dict]:
    lines = text.splitlines()
    matches: list[dict] = []
    for i, line in enumerate(lines):
        m = re.match(r"^(test|lint|typecheck|build)\s*:\s*(.*)$", line.strip(), re.I)
        if not m:
            continue
        task = m.group(1).lower()
        cmd = m.group(2).strip()
        if not cmd:
            for nxt in lines[i + 1:]:
                if nxt.strip() and not nxt[:1].isspace():
                    break
                if nxt.strip() and not nxt.strip().startswith("#"):
                    cmd = nxt.strip()
                    break
        cmd = _clean_command(cmd, max_chars)
        if cmd:
            matches.append(_match(
                task, cmd, "makefile", "Makefile",
                f"Makefile {task} recipe", path, max_chars,
            ))
    return matches


def _extract_tool_config(text, path, filename, max_chars) -> list[dict]:
    table = {
        "mypy.ini": ("typecheck", "mypy ."),
        ".flake8": ("lint", "flake8 ."),
        "ruff.toml": ("lint", "ruff check ."),
    }
    if filename not in table:
        return []
    task, cmd = table[filename]
    return [_match(task, cmd, "native", filename, filename + " present", path, max_chars)]


def _extract_package_json(text, path, max_chars) -> list[dict]:
    try:
        data = json.loads(text)
    except Exception:
        return []
    scripts = data.get("scripts") if isinstance(data, dict) else None
    if not isinstance(scripts, dict):
        return []
    matches: list[dict] = []
    for key in _TASKS:
        val = scripts.get(key)
        if not isinstance(val, str) or not val.strip():
            continue
        raw = val.strip()
        cmd = raw if (" " in raw or raw.startswith(("npm", "npx", "yarn", "pnpm"))) else f"npm run {key}"
        matches.append(_match(
            key, cmd, "package", "package.json",
            f"package.json scripts.{key} = {raw}", path, max_chars,
        ))
    return matches


def _extract_ci(text, path, max_chars) -> list[dict]:
    matches: list[dict] = []
    for line in text.splitlines():
        m = re.match(r"^\s*(?:-\s*)?run:\s*(.+?)\s*$", line)
        if not m:
            continue
        cmd = m.group(1).strip().strip("'\"")
        low = cmd.lower()
        task = None
        if re.search(r"\bpytest\b|\bnpm\s+test\b|\byarn\s+test\b", low):
            task = "test"
        elif re.search(r"\bruff\b|\bflake8\b|\bnpm\s+run\s+lint\b", low):
            task = "lint"
        elif re.search(r"\bmypy\b", low):
            task = "typecheck"
        elif re.search(r"\bnpm\s+run\s+build\b|\bpython\s+-m\s+build\b|\bmake\s+build\b", low):
            task = "build"
        if task:
            matches.append(_match(
                task, _clean_command(cmd, max_chars), "ci", "ci-workflow",
                f"CI run line declares {task} tool", path, max_chars,
            ))
    return matches


# --------------------------------------------------------------------------- #
# config loading (inline offline path or guarded disk path)                   #
# --------------------------------------------------------------------------- #
def _load_configs(params, cfg, max_files, max_chars):
    """Return (configs, scanned, denied, truncated, error)."""
    configs: list[dict] = []
    scanned: list[dict] = []
    denied: list[dict] = []
    truncated = False
    wd_display = _clean_str(params.get("working_dir") or cfg.get("working_dir") or "", max_chars)

    raw_inline = params.get("configs_json", cfg.get("configs_json", ""))
    inline_provided = raw_inline not in (None, "", [], {})
    if inline_provided:
        try:
            loaded = json.loads(raw_inline) if isinstance(raw_inline, str) else raw_inline
        except Exception as exc:
            return configs, scanned, denied, False, f"malformed configs_json: {type(exc).__name__}"
        if not isinstance(loaded, list):
            return configs, scanned, denied, False, "configs_json must be a JSON list of {path,text}"
        for item in loaded:
            if len(configs) >= max_files:
                truncated = True
                break
            if not isinstance(item, dict) or item.get("text") is None:
                continue
            raw_text = str(item.get("text"))
            if len(raw_text) > _MAX_FILE_BYTES:
                truncated = True
            path = _clean_str(item.get("path"), max_chars) or "(inline)"
            configs.append({"path": path, "text": raw_text[:_MAX_FILE_BYTES]})
            scanned.append({"path": path, "found": True})
        return configs, scanned, denied, truncated, ""

    wd_raw = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."
    try:
        base = resolve_fs_path(wd_raw, app_config=cfg, default=".", must_exist=True, expect="dir")
    except Exception as exc:
        res = path_error_result(exc, wd_raw)
        denied.append({"path": wd_raw, "error": res.get("error", str(exc))})
        return configs, scanned, denied, False, res.get("error", str(exc))

    candidates = [os.path.join(base, name) for name in _CONFIG_NAMES]
    try:
        for name in sorted(os.listdir(base)):
            if re.match(r"^requirements.*\.txt$", name, re.I):
                candidates.append(os.path.join(base, name))
    except OSError:
        pass
    ci_dir = os.path.join(base, _CI_DIR)
    if os.path.isdir(ci_dir):
        for name in sorted(os.listdir(ci_dir)):
            if name.endswith(_CI_SUFFIXES):
                candidates.append(os.path.join(ci_dir, name))

    real_base = os.path.realpath(base)
    for fp in candidates:
        if len(configs) >= max_files:
            truncated = True
            break
        disp = os.path.relpath(fp, base).replace(os.sep, "/")
        if not os.path.isfile(fp):
            scanned.append({"path": disp, "found": False})
            continue
        try:
            resolved = resolve_fs_path(fp, app_config=cfg, default=base, must_exist=True, expect="file")
            if os.path.commonpath([os.path.realpath(resolved), real_base]) != real_base:
                raise ValueError("symlink escapes project root")
        except Exception as exc:
            denied.append({"path": disp, "error": str(exc)})
            continue
        try:
            with open(fp, "rb") as fh:
                data = fh.read(_MAX_FILE_BYTES + 1)
        except OSError:
            scanned.append({"path": disp, "found": False})
            continue
        if len(data) > _MAX_FILE_BYTES:
            truncated = True
        configs.append({"path": disp, "text": data[:_MAX_FILE_BYTES].decode("utf-8", errors="replace")})
        scanned.append({"path": disp, "found": True})
    return configs, scanned, denied, truncated, ""


# --------------------------------------------------------------------------- #
# self-tab state read (same pattern every read-only dev gate uses)            #
# --------------------------------------------------------------------------- #
def _tab_field(rec, name: str, default=None):
    try:
        if isinstance(rec, dict) and name in rec:
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec) -> dict:
    raw_params = _tab_field(rec, "params")
    if isinstance(raw_params, dict):
        params = raw_params
    elif raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    else:
        params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": _tab_field(rec, "app_id", "") or "",
        "tab_label": _tab_field(rec, "tab_label") or None,
        "params": params,
    }


def _live_tabs(ctx, agent_id: str, max_tabs: int = 200) -> list[dict]:
    if not agent_id or ctx is None:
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
    for key in ("result", "last_result"):
        candidate = params.get(key)
        if isinstance(candidate, dict) and "success" in candidate:
            return candidate
    ctx = getattr(handler, "ctx", None)
    agent_id = str(params.get("agent_id", "") or "")
    tab_label = params.get("_tab_label") or params.get("tab_label")
    for tab in _live_tabs(ctx, agent_id):
        if tab.get("app_id") != _APP_ID:
            continue
        if tab_label and tab.get("tab_label") not in (None, tab_label):
            continue
        state = tab["params"].get("result")
        if isinstance(state, dict) and "success" in state:
            return state
    return None


# --------------------------------------------------------------------------- #
# result builders                                                             #
# --------------------------------------------------------------------------- #
def _fail(error: str, op: str = "probe", denied=None) -> dict:
    return {
        "success": False, "op": op, "working_dir": "", "files_scanned": [],
        "commands": {}, "primary": "", "unknown": [], "run_hint": "",
        "scorecard_hint": "", "selector_hint": "", "clean": False,
        "truncated": False, "denied_paths": denied or [], "error": error,
        "past_action_summary": f"toolchain_probe failed: {error}",
    }


def _cleared() -> dict:
    return {
        "success": True, "op": "clear", "working_dir": "", "files_scanned": [],
        "commands": {}, "primary": "", "unknown": [], "run_hint": "",
        "scorecard_hint": "", "selector_hint": "", "clean": False,
        "truncated": False, "denied_paths": [],
        "past_action_summary": "toolchain_probe: cleared",
    }


def execute_toolchain_probe(params: dict, cfg: dict,
                            handler: Optional[AppHandler] = None) -> dict:
    op = str(params.get("op") or cfg.get("op") or "probe").strip().lower()
    if op not in ("probe", "list", "clear"):
        return _fail(f"invalid op: {op}")
    if op == "clear":
        return _cleared()
    if op == "list":
        prior = _prior_result(params, handler)
        if prior is None:
            return _fail("no previous report to list (run op=probe first)", op="list")
        out = dict(prior)
        out["op"] = "list"
        out["past_action_summary"] = (
            f"toolchain_probe: list -> files={len(out.get('files_scanned', []) or [])} "
            f"primary={out.get('primary') or '(none)'}"
        )
        return out

    max_files = _coerce_int(params.get("max_files", cfg.get("max_files", 20)), 20, 1, _MAX_FILES_CAP)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 200)), 200, 1, _MAX_CHARS_CAP)
    max_unknown = _coerce_int(params.get("max_unknown", cfg.get("max_unknown", 4)), 4, 1, _MAX_UNKNOWN_CAP)
    include_convention = _as_bool(
        params.get("include_convention", cfg.get("include_convention", True)), True)
    wd_display = _clean_str(
        params.get("working_dir") or cfg.get("working_dir") or "", max_chars)
    tasks_raw = params.get("tasks", cfg.get("tasks", "test,lint,typecheck,build"))
    requested = _parse_tasks(tasks_raw)
    if not requested:
        return _fail("no valid tasks (want test,lint,typecheck,build)")

    configs, scanned, denied, truncated, error = _load_configs(params, cfg, max_files, max_chars)
    if error:
        return _fail(error, denied=denied)

    # Extract matches from every recognized config (file order = tie-break).
    matches: list[dict] = []
    for order, conf in enumerate(configs):
        path, text = conf["path"], conf["text"]
        name = os.path.basename(path)
        if name == "pyproject.toml":
            found = _extract_pyproject(text, path, max_chars)
        elif name in ("setup.cfg", "tox.ini", "pytest.ini"):
            found = _extract_ini(text, path, name, max_chars)
        elif name == "Makefile":
            found = _extract_makefile(text, path, max_chars)
        elif name in ("mypy.ini", ".flake8", "ruff.toml"):
            found = _extract_tool_config(text, path, name, max_chars)
        elif name == "package.json":
            found = _extract_package_json(text, path, max_chars)
        elif "/.github/workflows/" in path.replace("\\", "/"):
            found = _extract_ci(text, path, max_chars)
        else:
            found = []
        for m in found:
            m["_order"] = order
            matches.append(m)

    # Highest-confidence declared match per task; ties break by file order.
    chosen: dict[str, dict] = {}
    for m in matches:
        if m["task"] not in requested:
            continue
        cur = chosen.get(m["task"])
        if cur is None:
            chosen[m["task"]] = m
            continue
        rank, cur_rank = _CAT_RANK[m["_category"]], _CAT_RANK[cur["_category"]]
        if rank > cur_rank or (rank == cur_rank and m["_order"] < cur["_order"]):
            chosen[m["task"]] = m

    declared = {t for t in requested
                if t in chosen and chosen[t]["_category"] != "convention"}
    clean = declared == set(requested)

    unknown: list[dict] = []
    for task in requested:
        if task in chosen:
            continue
        hint = _CONVENTION[task] if include_convention else ""
        if hint:
            cm = _match(task, hint, "convention", "convention",
                        "low-confidence convention hint", "(convention)", max_chars)
            cm["_order"] = 10 ** 6
            chosen[task] = cm
        if len(unknown) < max_unknown:
            unknown.append({
                "task": task,
                "reason": f"no {task} command declared in scanned config",
                "convention_hint": hint,
            })
        else:
            truncated = True

    commands: dict[str, dict] = {}
    for task in requested:
        m = chosen.get(task)
        if not m:
            continue
        commands[task] = {
            "command": m["command"], "source": m["source"],
            "confidence": m["confidence"], "reason": m["reason"],
            "source_path": m["source_path"],
        }

    # Primary: highest confidence first, then task order test>lint>...>build.
    best = None
    for task in requested:
        m = chosen.get(task)
        if not m:
            continue
        key = (_CAT_RANK[m["_category"]], -_TASKS.index(task))
        if best is None or key > best[0]:
            best = (key, m["command"])
    primary = best[1] if best else ""

    if len(denied) > _MAX_UNKNOWN_CAP:
        truncated = True
        denied = denied[:_MAX_UNKNOWN_CAP]

    hint_cap = max(max_chars, _MAX_CHARS_CAP)

    def _hint(raw: str) -> str:
        nonlocal truncated
        out, t, _ = truncate_text(raw, max_chars=hint_cap, marker="...")
        truncated = truncated or t
        return out

    run_hint = _hint(json.dumps({
        "command": primary,
        "working_dir": wd_display,
        "timeout_seconds": 60000,
        "confirm_reminder": "suggestion only - set confirm=true after human review",
    }, ensure_ascii=False)) if primary else ""

    evidence = "; ".join(
        f"{t}={commands[t]['command']}" for t in requested if t in commands) or "no commands discovered"
    scorecard_hint = _hint(json.dumps({
        "results": {"toolchain_probe": {"ok": clean, "note": evidence}},
    }, ensure_ascii=False))

    selector_hint = _hint(json.dumps({
        "op": "map", "working_dir": wd_display, "paths": [],
        "runner_hint": commands.get("test", {}).get("command", ""),
    }, ensure_ascii=False))

    return {
        "success": True, "op": "probe", "working_dir": wd_display,
        "files_scanned": scanned, "commands": commands, "primary": primary,
        "unknown": unknown, "run_hint": run_hint,
        "scorecard_hint": scorecard_hint, "selector_hint": selector_hint,
        "clean": clean, "truncated": truncated, "denied_paths": denied,
        "past_action_summary": (
            f"toolchain_probe: probe -> files={len(scanned)} "
            f"found={len(declared)}/{len(requested)} clean={bool(clean)}"
            + (" (truncated)" if truncated else "")
        ),
    }


# --------------------------------------------------------------------------- #
# interface + handler                                                         #
# --------------------------------------------------------------------------- #
def generate_toolchain_probe_interface(params: dict, tab_label: Optional[str] = None,
                                       result: Optional[dict] = None) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    request_lines: list[str] = []
    if params.get("working_dir"):
        request_lines.append(f"  Dir: {_clean_str(params['working_dir'], 120)}")
    elif params.get("configs_json"):
        request_lines.append("  Source: inline configs_json")
    if params.get("tasks"):
        request_lines.append(f"  Tasks: {_clean_str(str(params['tasks']), 120)}")

    def success_lines(res: dict):
        cmds = res.get("commands", {}) or {}
        unknown = res.get("unknown", []) or []
        declared = sum(1 for v in cmds.values() if v.get("confidence") != "convention")
        lines = [
            f"  Files: {len(res.get('files_scanned', []) or [])}  Tasks: {len(cmds)}  "
            f"Found: {declared}/{len(cmds)}  Unknown: {len(unknown)}  "
            f"Clean: {str(bool(res.get('clean'))).lower()}",
        ]
        rows: list[str] = []
        for task in _TASKS:
            c = cmds.get(task)
            if c:
                rows.append(
                    f"{task} -> {c.get('command', '')} "
                    f"({c.get('source', '')}, {c.get('confidence', '')})"
                )
        for u in unknown:
            rows.append(f"unknown: {u.get('task', '')} (hint={u.get('convention_hint') or '-'})")
        for d in (res.get("denied_paths", []) or []):
            rows.append(f"denied: {d.get('path', '')}")
        if res.get("primary"):
            rows.append("Next: " + str(res["primary"]) + " (confirm before running)")
        body, pre_trunc, _, _ = truncate_lines(
            "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
        )
        lines.extend("  " + line for line in body.splitlines())
        if pre_trunc or res.get("truncated"):
            lines.append("  (capped: files/rows/chars)")
        return lines

    return build_interface(
        _APP_ID, tab_label, request_lines, result, success_lines, _EMPTY_HINT,
    )


class ToolchainProbeHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_toolchain_probe_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_toolchain_probe(params, cfg, self)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "result": stored,
                    "working_dir": params.get("working_dir", ""),
                    "tasks": params.get("tasks", ""),
                    "agent_id": params.get("agent_id", ""),
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"toolchain_probe failed: {result.get('error', 'unknown error')}"
        cmds = result.get("commands", {}) or {}
        return (
            f"toolchain_probe: {result.get('op', 'probe')} -> files="
            f"{len(result.get('files_scanned', []) or [])} found={len(cmds)} "
            f"clean={bool(result.get('clean'))}"
        )
