from __future__ import annotations

import os
import subprocess
from typing import Optional

from apps._lib.output import truncate_lines
from apps._lib.path_guard import PathAccessError, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

_APP_ID = "git"

_ALLOWED_OPERATIONS = ("status", "diff", "log", "commit")
_MAX_LOG_LIMIT = 50
_MAX_TIMEOUT_SECONDS = 15
_RESULT_MAX_LINES = 200
_RESULT_MAX_CHARS = 8000
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 4000

# Never prompt, never page, never touch the index opportunistically.
_GIT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_PAGER": "cat",
    "LC_ALL": "C",
    "LANG": "C",
}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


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


def _fail(operation: str, error: str, working_dir=None) -> dict:
    return {
        "success": False,
        "operation": operation,
        "working_dir": str(working_dir) if working_dir is not None else "",
        "error": error,
        "exit_code": -1,
        "stdout": "",
        "stderr": "",
        "truncated": False,
        "past_action_summary": f"git {operation} failed: {error}",
    }


def _resolve_repo_dir(raw_working_dir, app_config: dict) -> str:
    candidate = "" if raw_working_dir is None else str(raw_working_dir).strip()
    if not candidate:
        candidate = str(app_config.get("working_dir") or ".").strip() or "."
    return resolve_fs_path(
        candidate,
        app_config=app_config,
        default=".",
        must_exist=True,
        expect="dir",
    )


def _resolve_stage_paths(paths, repo: str, app_config: dict) -> list[str]:
    if isinstance(paths, (list, tuple)):
        items = [str(p) for p in paths if str(p).strip()]
    elif isinstance(paths, str):
        items = [p.strip() for p in paths.replace("\n", ",").split(",") if p.strip()]
    else:
        items = []
    resolved: list[str] = []
    for item in items:
        # Anchor relative paths at the repository working_dir (not process cwd).
        candidate = item if os.path.isabs(item) else os.path.join(repo, item)
        path = resolve_fs_path(candidate, app_config=app_config, default=repo, must_exist=True)
        try:
            inside = os.path.commonpath([path, repo]) == repo
        except Exception:
            inside = False
        if not inside:
            raise PathAccessError(f"Commit path '{item}' resolves outside working_dir '{repo}'")
        resolved.append(path)
    return resolved


def _run_git(repo: str, args: list[str], timeout_seconds: int) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.update(_GIT_ENV)
    return subprocess.run(
        ["git", "--no-pager", "-C", repo] + args,
        shell=False,
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
    )


def execute_git(
    operation,
    working_dir=None,
    limit=10,
    message="",
    paths=None,
    confirm=False,
    app_config=None,
    timeout_seconds=10,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    op = str(operation or "status").strip().lower()
    if op not in _ALLOWED_OPERATIONS:
        return _fail(str(operation or ""), f"Unsupported operation: {operation}. Allowed: {', '.join(_ALLOWED_OPERATIONS)}")

    try:
        repo = _resolve_repo_dir(working_dir, cfg)
    except Exception as e:
        return path_error_result(e, working_dir if working_dir is not None else ".")

    timeout_seconds = _coerce_int(timeout_seconds, 10, 1, _MAX_TIMEOUT_SECONDS)
    try:
        if op == "status":
            args = ["status", "--short", "--branch"]
        elif op == "diff":
            args = ["diff"]
        elif op == "log":
            args = ["log", "--oneline", "-n", str(_coerce_int(limit, 10, 1, _MAX_LOG_LIMIT))]
        else:  # commit
            msg = str(message or "").strip()
            if not msg:
                return _fail(op, "A non-empty 'message' is required for commit", repo)
            if not _as_bool(confirm):
                return _fail(op, "Commit is a state change: set confirm=true to proceed", repo)
            staged = _resolve_stage_paths(paths, repo, cfg)
            if staged:
                add_proc = _run_git(repo, ["add", "--"] + staged, timeout_seconds)
                if add_proc.returncode != 0:
                    err = (add_proc.stderr or add_proc.stdout or "git add failed").strip()
                    return _fail(op, f"git add failed: {err}", repo)
                args = ["commit", "-m", msg]
            else:
                args = ["commit", "-a", "-m", msg]

        proc = _run_git(repo, args, timeout_seconds)
    except subprocess.TimeoutExpired:
        return _fail(op, f"git timed out after {timeout_seconds}s", repo)
    except Exception as e:
        return _fail(op, str(e), repo)

    stdout, out_trunc, out_lines, out_chars = truncate_lines(
        proc.stdout or "", max_lines=_RESULT_MAX_LINES, max_chars=_RESULT_MAX_CHARS
    )
    stderr, err_trunc, _, _ = truncate_lines(
        proc.stderr or "", max_lines=_RESULT_MAX_LINES, max_chars=_RESULT_MAX_CHARS
    )
    ok = proc.returncode == 0
    result = {
        "success": ok,
        "operation": op,
        "working_dir": repo,
        "command": "git " + " ".join(args),
        "exit_code": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "stdout_lines": out_lines,
        "stdout_chars": out_chars,
        "truncated": bool(out_trunc or err_trunc),
    }
    if not ok:
        result["error"] = (stderr or stdout or f"git exited {proc.returncode}").strip()
    result["past_action_summary"] = (
        f"git {op} in {repo} -> exit {proc.returncode}"
        + (" (output truncated)" if result["truncated"] else "")
    )
    return result


def generate_git_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    from apps._lib.interface import build_interface

    if result is None:
        result = params.get("result") or params.get("last_result")

    op = params.get("operation") or (result or {}).get("operation") or ""
    wd = params.get("working_dir") or (result or {}).get("working_dir") or ""

    request_lines: list[str] = []
    if op:
        request_lines.append(f"  Operation: {op}")
    if wd:
        request_lines.append(f"  Working dir: {wd}")

    def success_lines(res: dict):
        lines = [
            f"  Working dir: {res.get('working_dir') or wd}",
            f"  Exit code: {res.get('exit_code')}",
        ]
        shown, truncated, total_lines, total_chars = truncate_lines(
            res.get("stdout") or "",
            max_lines=_INTERFACE_MAX_LINES,
            max_chars=_INTERFACE_MAX_CHARS,
        )
        lines.append("")
        if shown.strip():
            for line in shown.splitlines():
                lines.append("  " + line)
        else:
            lines.append("  (no output)")
        if truncated:
            lines.append(f"  ... (output truncated: {total_lines} lines, {total_chars} chars)")
        err = res.get("stderr") or ""
        if err.strip():
            lines.append("  stderr:")
            for line in truncate_lines(err, max_lines=5, max_chars=500)[0].splitlines():
                lines.append("    " + line)
        return lines

    return build_interface(
        "git",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"operation": "status", "working_dir": "..."}.',
    )


class GitHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_git_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        app_config = _app_config_from(params, self)
        result = execute_git(
            operation=params.get("operation", "status"),
            working_dir=params.get("working_dir"),
            limit=params.get("limit", 10),
            message=params.get("message", ""),
            paths=params.get("paths"),
            confirm=params.get("confirm", False),
            app_config=app_config,
            timeout_seconds=params.get("timeout_seconds", 10),
        )

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["operation"] = result.get("operation", params.get("operation", "status"))
            stored["working_dir"] = result.get("working_dir", params.get("working_dir", ""))
            result["_update_tabs"] = [
                {
                    "app_id": "git",
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"git failed: {result.get('error', 'unknown error')}"
        return f"git {result.get('operation', params.get('operation', '?'))} -> exit {result.get('exit_code')}"
