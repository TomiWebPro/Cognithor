from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
from typing import Any, Optional, Sequence

from apps._lib.output import truncate_lines, truncate_text
from apps._lib.interface import action_summary
from apps._lib.path_guard import PathAccessError, path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "git"

_ALLOWED_OPERATIONS = ("status", "diff", "log", "commit")
_MAX_LOG_LIMIT = 50
_MAX_TIMEOUT_SECONDS = 15
_RESULT_MAX_LINES = 200
_RESULT_MAX_CHARS = 8000
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 4000

# Issue #175: never inherit the parent environment. It carries provider API
# keys, the JWT secret and DB key material — none of which a "read-only" git
# command needs. Mirror python_sandbox's minimal env instead of os.environ.copy().
_GIT_ENV = {
    "PATH": "/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    # Never prompt, never page, never touch the index opportunistically.
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_PAGER": "cat",
}

# Issue #175: command-line config has the highest precedence, so pin the keys
# that git could otherwise turn into command execution from a model-writable
# .git/config. Refuse the repo outright for keys we cannot neutralize without
# changing the meaning of a normal diff (see _EXEC_CONFIG_KEYS below).
_GIT_SAFE_OVERRIDES = [
    "core.hooksPath=/dev/null",
    "core.fsmonitor=",
    "credential.helper=",
    "core.pager=cat",
    "core.sshCommand=",
    "core.askpass=",
    # Issue #249: defense in depth for the signing family. A confirmed commit
    # must never invoke a model-writable gpg.program even if the refusal gate
    # is bypassed.
    "commit.gpgsign=false",
    "gpg.program=",
    "gpg.format=openpgp",
    "gpg.ssh.program=",
]
_EXEC_CONFIG_KEYS = {
    "diff.external",
    "core.fsmonitor",
    "core.sshcommand",
    "core.askpass",
    "credential.helper",
    # Issue #249: gpg.format selects the signing backend (ssh -> gpg.ssh.program).
    "gpg.format",
}
# Issue #228: a fixed key list misses per-driver execution keys selected by a
# model-writable .gitattributes. These families execute commands too and cannot
# be neutralized by a fixed `-c` override without changing a normal diff.
_EXEC_CONFIG_PATTERNS = (
    re.compile(r"^diff\..+\.(textconv|command)$", re.IGNORECASE),
    re.compile(r"^filter\..+\.(clean|smudge|process)$", re.IGNORECASE),
)
# Config that belongs to the machine, not to the repository. Git for Windows and
# Git LFS put execution keys there, so these are switched off per command
# instead of refusing every repository on such a machine.
_HOST_CONFIG_SCOPES = frozenset({"system", "global"})
# Issue #249: git keeps adding key families whose final component names an
# external program or a filter action (gpg.program, gpg.ssh.program,
# commit.gpgsign, diff.<driver>.command, ...). Match the final segment so the
# next family cannot slip past a fixed list.
_EXEC_CONFIG_SUFFIXES = frozenset({
    "program",
    "external",
    "textconv",
    "clean",
    "smudge",
    "process",
    "command",
    "gpgsign",
})


def _is_exec_config_key(name: str) -> bool:
    """True for exact, patterned, or execution-shaped config keys.

    Covers #175 exact names, #228 driver patterns, and #249's final-segment
    family (program/external/textconv/clean/smudge/process/command/gpgsign).
    """
    key = name.strip().lower()
    if key in _EXEC_CONFIG_KEYS:
        return True
    if any(p.match(key) for p in _EXEC_CONFIG_PATTERNS):
        return True
    return key.rsplit(".", 1)[-1] in _EXEC_CONFIG_SUFFIXES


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
    return failure_result("git", error,
                          defaults={"operation": operation, "working_dir": str(working_dir) if working_dir is not None else "", "exit_code": -1, "stdout": "", "stderr": ""},
                          summary=f"git {operation} failed: {error}")


def _is_in_git_dir(path: str) -> bool:
    """True when path itself lives inside a .git metadata directory (issue #175)."""
    return ".git" in os.path.normpath(path).replace("\\", "/").split("/")


def _resolve_repo_dir(raw_working_dir, app_config: dict) -> str:
    candidate = "" if raw_working_dir is None else str(raw_working_dir).strip()
    if not candidate:
        candidate = str(app_config.get("working_dir") or ".").strip() or "."
    repo = resolve_fs_path(
        candidate,
        app_config=app_config,
        default=".",
        must_exist=True,
        expect="dir",
    )
    if _is_in_git_dir(repo):
        raise PathAccessError(
            f"Working dir '{candidate}' resolves inside a .git directory; "
            "git metadata must not be used as a repository root"
        )
    return repo


def _resolve_git_dir(repo: str, app_config: dict) -> str:
    """Return the in-jail git metadata directory for a repository.

    Issue #237: git follows a ``gitdir:`` pointer stored in a regular ``.git``
    file, which can redirect every subcommand's metadata reads/writes to a
    path outside the filesystem jail. Resolve that pointer through the shared
    path guard and refuse it when it escapes. A symlinked ``.git`` is resolved
    through the guard too, so a link out of the jail is rejected here as well.
    """
    dotgit = os.path.join(repo, ".git")
    if not os.path.lexists(dotgit):
        raise PathAccessError(
            f"Repository '{repo}' has no .git metadata; refusing to run git "
            "against a directory whose repository location git would guess"
        )
    # realpath + containment on the .git entry itself closes a symlink escape.
    dotgit = resolve_fs_path(dotgit, app_config=app_config, must_exist=True)
    if os.path.isdir(dotgit):
        return dotgit
    if os.path.isfile(dotgit):
        # Worktree/submodule form: `gitdir: <path>` (relative paths are from
        # the directory holding the .git file, i.e. the repository root).
        try:
            with open(dotgit, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read(4096)
        except OSError as e:
            raise PathAccessError(f"Cannot read .git pointer in '{repo}': {e}")
        target = ""
        for line in content.splitlines():
            line = line.strip()
            if line.lower().startswith("gitdir:"):
                target = line.split(":", 1)[1].strip()
                break
        if not target:
            raise PathAccessError(
                f"Repository '{repo}' has a .git file without a usable gitdir: pointer"
            )
        candidate = target if os.path.isabs(target) else os.path.join(repo, target)
        return resolve_fs_path(
            candidate, app_config=app_config, must_exist=True, expect="dir"
        )
    raise PathAccessError(f"Repository '{repo}' has an unusable .git metadata entry")


def _git_base_cmd(repo: str, gitdir: str) -> list[str]:
    """Global git options that pin metadata + work tree to the jail (issue #237).

    With both explicitly set, git cannot re-follow a ``.git`` pointer or a
    ``core.worktree`` config value out of the allowed roots.
    """
    return [
        "git", "--no-pager",
        f"--git-dir={gitdir}",
        f"--work-tree={repo}",
    ]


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
        if _is_in_git_dir(path):
            raise PathAccessError(f"Commit path '{item}' resolves inside a .git directory")
        resolved.append(path)
    return resolved


def _host_overrides(key: str) -> list[str]:
    """``-c`` values that stop a machine-wide execution key from running."""
    pinned = {o.split("=", 1)[0].lower() for o in _GIT_SAFE_OVERRIDES}
    if key.lower() in pinned:
        return []
    overrides = [f"{key}="]
    if key.lower().startswith("filter."):
        # Without its program a filter must fail. Otherwise git would silently
        # store the raw file, for example instead of a Git LFS pointer.
        overrides.append(key.rsplit(".", 1)[0] + ".required=true")
    return overrides


def _check_exec_config(
    repo: str, gitdir: str, timeout_seconds: int
) -> tuple[Optional[str], list[str]]:
    """Refuse repos whose config can make git execute a command (issue #175).

    Returns ``(error, overrides)``. A model with write access inside the jail
    can edit .git/config. Reading the effective config (includes resolved) with
    a minimal env executes nothing; any execution-capable key with a value is a
    policy error rather than a silent no-op, so the human reading the tab sees
    what was refused. Issue #228: cover patterned `diff.<driver>.textconv` and
    `filter.<driver>.clean|smudge|process` keys as well as the fixed list, so a
    .gitattributes-selected driver cannot turn a read-only diff or a confirmed
    `git add` into command execution. Issue #237: metadata + work tree are
    pinned so this probe reads the in-jail config, not one an out-of-jail
    `gitdir:` pointer would redirect it to.

    The same keys in the machine's own config are not the repository's doing:
    they come back as ``overrides`` that keep them from running.
    """
    try:
        proc = subprocess.run(
            _git_base_cmd(repo, gitdir) + ["config", "--list", "-z", "--show-scope"],
            shell=False,
            env=_GIT_ENV,
            capture_output=True,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return "git config probe timed out; refusing to run git", []
    except Exception as e:
        return f"git config probe failed: {e}", []
    if proc.returncode == 129:  # usage error: --show-scope is unknown
        return "git 2.26 or newer is needed to check the repository config", []
    if proc.returncode != 0:
        return (proc.stderr or proc.stdout or b"git config probe failed").decode(
            "utf-8", "replace"
        ).strip(), []
    # Every entry is "<scope>NUL<key>LF<value>NUL".
    parts = (proc.stdout or b"").split(b"\0")
    if len(parts) % 2 == 0:
        return "git config probe returned an unreadable list; refusing to run git", []
    overrides: list[str] = []
    for scope, entry in zip(parts[:-1:2], parts[1::2]):
        raw_key, _, value = entry.partition(b"\n")
        key = raw_key.decode("utf-8", "replace").strip()
        if not _is_exec_config_key(key) or not value.strip():
            continue
        if scope.decode("ascii", "replace") not in _HOST_CONFIG_SCOPES:
            return (
                f"Refusing git in '{repo}': repository config sets execution key "
                f"'{key.lower()}'. A model-writable .git/config must not drive command execution."
            ), []
        if "=" in key or "\ufffd" in key:
            # `-c` cannot name this key, so it cannot be switched off.
            return (
                f"Refusing git in '{repo}': the machine's git config sets execution key "
                f"'{key}', which cannot be switched off."
            ), []
        overrides.extend(_host_overrides(key))
    return None, overrides


def _explain_filter_error(error: str, overrides: list[str]) -> str:
    """Say why a filter failed when its program was switched off on purpose."""
    if "filter '" in error and any(o.lower().startswith("filter.") for o in overrides):
        return (
            f"{error} (this app does not run filter programs from the machine's "
            "git config, so files they manage, such as Git LFS files, are not supported)"
        )
    return error


def _run_git(
    repo: str,
    gitdir: str,
    args: list[str],
    timeout_seconds: int,
    overrides: Sequence[str] = (),
) -> subprocess.CompletedProcess:
    cmd = _git_base_cmd(repo, gitdir)
    for override in [*overrides, *_GIT_SAFE_OVERRIDES]:
        cmd.extend(["-c", override])
    cmd.extend(args)
    # Issue #305: never buffer unbounded child output in parent RAM. Read at
    # most _RESULT_MAX_CHARS + 1 bytes per stream, then kill the child; the
    # existing truncate_lines render cap below stays byte-identical.
    limit = _RESULT_MAX_CHARS + 1
    proc = subprocess.Popen(
        cmd,
        shell=False,
        cwd=repo,
        env=_GIT_ENV,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    out: list[bytes] = [b"", b""]

    def _read(idx: int, stream: Any) -> None:
        try:
            out[idx] = stream.read(limit) or b""
        except Exception:
            out[idx] = b""

    threads = [
        threading.Thread(target=_read, args=(0, proc.stdout), daemon=True),
        threading.Thread(target=_read, args=(1, proc.stderr), daemon=True),
    ]
    for t in threads:
        t.start()
    try:
        proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (AttributeError, ProcessLookupError, PermissionError, OSError):
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    for t in threads:
        t.join(timeout=5)
    for stream in (proc.stdout, proc.stderr):
        try:
            stream.close()
        except Exception:
            pass
    stdout = out[0][:limit].decode("utf-8", errors="replace")
    stderr = out[1][:limit].decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)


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
        # Issue #237: resolve and confine the metadata dir before any git
        # subcommand (including the config probe) can follow a .git pointer.
        gitdir = _resolve_git_dir(repo, cfg)
    except Exception as e:
        return path_error_result(e, working_dir if working_dir is not None else ".")

    timeout_seconds = _coerce_int(timeout_seconds, 10, 1, _MAX_TIMEOUT_SECONDS)

    # Issue #175: fail closed before any git subcommand runs. The -c overrides
    # in _run_git neutralize config-driven hooks; this check makes the refusal
    # observable for keys (notably diff.external) we cannot neutralize without
    # silently changing what a normal diff returns.
    exec_config_error, overrides = _check_exec_config(repo, gitdir, timeout_seconds)
    if exec_config_error:
        return _fail(op, exec_config_error, repo)

    try:
        if op == "status":
            args = ["status", "--short", "--branch"]
        elif op == "diff":
            # An emptied textconv or external diff program would make git fail,
            # so tell it not to look for one.
            args = ["diff", "--no-ext-diff", "--no-textconv"]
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
                add_proc = _run_git(repo, gitdir, ["add", "--"] + staged, timeout_seconds, overrides)
                if add_proc.returncode != 0:
                    err = (add_proc.stderr or add_proc.stdout or "git add failed").strip()
                    return _fail(op, f"git add failed: {_explain_filter_error(err, overrides)}", repo)
                args = ["commit", "-m", msg]
            else:
                args = ["commit", "-a", "-m", msg]

        proc = _run_git(repo, gitdir, args, timeout_seconds, overrides)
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
        result["error"] = _explain_filter_error(
            (stderr or stdout or f"git exited {proc.returncode}").strip(), overrides
        )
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
    from apps._lib.interface import build_interface, tab_result

    if result is None:
        result = tab_result(params)

    op = params.get("operation") or (result or {}).get("operation") or ""
    wd = params.get("working_dir") or (result or {}).get("working_dir") or ""

    request_lines: list[str] = []
    if op:
        # Issue #473: cap the display; execute keeps the full value.
        request_lines.append(f"  Operation: {truncate_text(str(op), max_chars=200, marker='...')[0]}")
    if wd:
        request_lines.append(f"  Working dir: {truncate_text(str(wd), max_chars=200, marker='...')[0]}")

    def success_lines(res: dict):
        lines = [
            f"  Working dir: {truncate_text(str(res.get('working_dir') or wd), max_chars=200, marker='...')[0]}",
            f"  Exit code: {res.get('exit_code')}",
        ]
        shown, truncated, total_lines, total_chars = truncate_lines(
            res.get("stdout") or "",
            max_lines=8,
            max_chars=_INTERFACE_MAX_CHARS,
        )
        lines.append("")
        if shown.strip():
            for line in shown.splitlines():
                lines.append("  " + line)
        else:
            lines.append("  (no output)")
        if truncated:
            lines.append(f"  ... ({total_lines - 8 if total_lines > 8 else 0} more lines in execute result — narrow the diff with paths, or lower log limit)")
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
        return action_summary(result, "git", lambda: f"git {result.get('operation', params.get('operation', '?'))} -> exit {result.get('exit_code')}")
