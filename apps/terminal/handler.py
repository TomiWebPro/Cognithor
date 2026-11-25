from __future__ import annotations

import os
import re
import shlex
import subprocess
from typing import Optional

from core.app.app_manager import AppHandler
from apps._lib.output import truncate_text
from apps._lib.path_guard import get_allowed_roots, resolve_fs_path

# Minimal safe allowlist policy: bare binaries only, no general-purpose interpreters.
ALLOWED_BINARIES = {"echo", "ls", "pwd", "cat", "date", "whoami", "uname"}
# Binaries whose arguments name filesystem paths (issue #070 filesystem jail).
_FS_ARG_BINARIES = {"cat", "ls"}
# Disallow shell metacharacters / chaining / redirection / subshells / newlines.
_FORBIDDEN_CHARS = re.compile(r"[;|&><`$(){}\\]|\n|\r")
_MAX_TIMEOUT_MS = 60000
_MAX_OUTPUT_CHARS = 4000
_MAX_RENDER_LINES = 120
_MAX_COMMAND_CHARS = 1024
_MAX_ARGS = 32
_MAX_ARG_CHARS = 512


def _date_reads_file_operand(argv: list[str]) -> bool:
    """True if a `date` invocation names a file operand.

    GNU `date` has two options that touch an arbitrary host path:
    `-f FILE` / `--file[=FILE]` ("read dates from FILE", echoed to stderr)
    and `-r FILE` / `--reference[=FILE]` ("display FILE's mtime"). The latter
    was the #238 jail escape: `date` is allowlisted but not a `_FS_ARG_BINARIES`
    member, so its operands never reach the shared path guard. `date` needs no
    file operand for legitimate clock reads, so any option carrying `-f` or
    `-r` (including short-option clusters and long-option abbreviations) is
    refused before execution.
    """
    for arg in argv[1:]:
        if arg.startswith("--"):
            name = arg[2:].split("=", 1)[0]
            # --file / --reference, their =PATH forms and unique
            # abbreviations (--fi, --fil, --re, --ref, --refer, ...).
            # --rfc-* is an output-format family, not a file operand, so it
            # stays usable; any other r-prefixed long option is refused.
            if name.startswith("f") or (name.startswith("r") and not name.startswith("rfc")):
                return True
        elif arg.startswith("-") and arg != "-" and ("f" in arg[1:] or "r" in arg[1:]):
            # Covers -f/-r, -fPATH/-rPATH and clusters such as -uf/-ur.
            return True
    return False


def _validate_and_tokenize_command(command: str) -> tuple[Optional[list[str]], Optional[str]]:
    if not command or not command.strip():
        return None, "Command is empty."
    if len(command) > _MAX_COMMAND_CHARS:
        return None, f"Command is too long (max {_MAX_COMMAND_CHARS} characters)."
    if _FORBIDDEN_CHARS.search(command):
        return None, "Command contains forbidden shell metacharacters or newlines (policy: allowlist only, no chaining/redirection)."
    try:
        argv = shlex.split(command)
    except ValueError as e:
        return None, f"Command could not be safely tokenized: {e}"
    if not argv:
        return None, "Command is empty."
    if len(argv) > _MAX_ARGS:
        return None, f"Too many arguments (max {_MAX_ARGS})."
    for arg in argv:
        if len(arg) > _MAX_ARG_CHARS:
            return None, f"Argument too long (max {_MAX_ARG_CHARS} characters)."
    first = argv[0]
    if "/" in first or first.startswith("."):
        return None, "Command must use an allowed binary name without path prefixes."
    if first not in ALLOWED_BINARIES:
        return None, (
            f"Command '{first}' is not allowed. Allowed binaries: {', '.join(sorted(ALLOWED_BINARIES))}."
        )
    if first == "date" and _date_reads_file_operand(argv):
        return None, (
            "Command 'date' with a file operand (-f/--file or -r/--reference) is not allowed: "
            "it can read arbitrary host files outside the filesystem jail."
        )
    return argv, None


def _confined_argv(
    argv: list[str],
    app_config: Optional[dict] = None,
) -> tuple[Optional[list[str]], Optional[str], str]:
    """Confine filesystem-path arguments and the child cwd to allowed roots.

    The workspace is the first existing allowed root (per-agent config
    ``fs_allow_roots``/``allowed_roots``, else the process cwd + temp dir).
    Path arguments to file/inspection binaries are resolved through the shared
    ``path_guard`` so absolute paths, traversal and symlink escapes outside the
    workspace are rejected with a clear, observable policy error.
    """
    roots = get_allowed_roots(app_config)
    cwd = next((r for r in roots if os.path.isdir(r)), os.getcwd())

    binary = argv[0]
    if binary not in _FS_ARG_BINARIES:
        return argv, None, cwd

    confined = [binary]
    for arg in argv[1:]:
        if arg.startswith("-") or arg == "-":
            # Options/stdin markers are not paths; cat/ls treat them as flags.
            confined.append(arg)
            continue
        # Resolve relative arguments against the confined workspace, not the
        # service process cwd, so config-driven roots stay authoritative.
        candidate = arg if os.path.isabs(arg) or arg.startswith("~") else os.path.join(cwd, arg)
        try:
            resolved = resolve_fs_path(
                candidate,
                app_config=app_config,
                must_exist=False,
                allow_missing_leaf=True,
            )
        except Exception as e:
            return None, f"Filesystem confinement: {e}", cwd
        confined.append(resolved)
    return confined, None, cwd


def _cap_output(s: str) -> tuple[str, int, bool]:
    if not s:
        return "", 0, False
    total = len(s)
    capped, truncated, _ = truncate_text(s, max_chars=_MAX_OUTPUT_CHARS, marker="\n... [truncated]")
    return capped, total, truncated


def execute_command(command: str, timeout_ms: int = 30000, app_config: Optional[dict] = None) -> dict:
    # Cap timeout
    if timeout_ms is None:
        timeout_ms = 30000
    try:
        timeout_ms = int(timeout_ms)
    except Exception:
        timeout_ms = 30000
    if timeout_ms < 1:
        timeout_ms = 1
    if timeout_ms > _MAX_TIMEOUT_MS:
        timeout_ms = _MAX_TIMEOUT_MS

    argv, err = _validate_and_tokenize_command(command)
    if err:
        return {
            "success": False,
            "command": command,
            "error": err,
            "stdout": "",
            "stderr": "",
            "exit_code": -1,
            "stdout_chars": 0,
            "stderr_chars": 0,
        }

    argv, err, cwd = _confined_argv(argv, app_config=app_config)
    if err:
        return {
            "success": False,
            "command": command,
            "error": err,
            "stdout": "",
            "stderr": "",
            "exit_code": -1,
            "stdout_chars": 0,
            "stderr_chars": 0,
            "workspace": cwd,
        }

    try:
        timeout_seconds = timeout_ms / 1000.0
        result = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            cwd=cwd,
        )
        stdout, stdout_chars, stdout_truncated = _cap_output(result.stdout or "")
        stderr, stderr_chars, stderr_truncated = _cap_output(result.stderr or "")
        return {
            "success": True,
            "command": command,
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": result.returncode,
            "stdout_chars": stdout_chars,
            "stderr_chars": stderr_chars,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
            "workspace": cwd,
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "command": command,
            "error": f"Command timed out after {timeout_ms}ms",
            "stdout": "",
            "stderr": "",
            "exit_code": -1,
            "stdout_chars": 0,
            "stderr_chars": 0,
        }
    except FileNotFoundError as e:
        return {
            "success": False,
            "command": command,
            "error": f"Shell not found: {e}",
            "stdout": "",
            "stderr": "",
            "exit_code": -1,
            "stdout_chars": 0,
            "stderr_chars": 0,
        }
    except OSError as e:
        return {
            "success": False,
            "command": command,
            "error": str(e),
            "stdout": "",
            "stderr": "",
            "exit_code": -1,
            "stdout_chars": 0,
            "stderr_chars": 0,
        }


def generate_terminal_interface(
    params: dict,
    tab_label: Optional[str] = None,
) -> str:
    label = f" ({tab_label})" if tab_label else ""
    lines = [
        f"[terminal]{label}",
        "  Status: Open",
        "",
    ]

    command = params.get("_last_command")
    stdout = params.get("_last_stdout") or ""
    stderr = params.get("_last_stderr") or ""
    exit_code = params.get("_last_exit_code")
    stdout_chars = params.get("_last_stdout_chars")
    stderr_chars = params.get("_last_stderr_chars")
    error = params.get("_last_error") or ""
    workspace = params.get("_last_workspace")

    if command is not None:
        lines.append(f"  $ {command}")
        if workspace:
            lines.append(f"  Workspace: {workspace}")
        if error:
            lines.append(f"  Policy: {error}")
        if exit_code is not None:
            lines.append(f"  Exit code: {exit_code}")
        if stdout_chars is not None or stderr_chars is not None:
            lines.append(
                f"  Output: stdout {stdout_chars if stdout_chars is not None else '?'} chars, "
                f"stderr {stderr_chars if stderr_chars is not None else '?'} chars"
            )

        def _render_stream(name: str, text: str) -> None:
            if not text:
                return
            stream_lines = text.splitlines()
            shown = stream_lines[:_MAX_RENDER_LINES]
            lines.append("")
            lines.append(f"  {name}:")
            for line in shown:
                lines.append(f"    {line}")
            if len(stream_lines) > len(shown):
                lines.append(f"    ... ({len(stream_lines) - len(shown)} more lines not shown)")

        _render_stream("stdout", stdout)
        _render_stream("stderr", stderr)
    else:
        lines.append("  No command executed yet. Run a command to see output here.")

    return "\n".join(lines)


class TerminalHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_terminal_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        command = params.get("command", "")
        timeout = params.get("timeout", 30000)
        result = execute_command(
            command,
            timeout_ms=int(timeout),
            app_config=params.get("_app_config"),
        )

        tab_label = params.get("_tab_label")
        update_spec = {
            "app_id": "terminal",
            "params": {
                "_last_command": result.get("command", command),
                "_last_stdout": result.get("stdout", ""),
                "_last_stderr": result.get("stderr", ""),
                "_last_exit_code": result.get("exit_code"),
                "_last_stdout_chars": result.get("stdout_chars", 0),
                "_last_stderr_chars": result.get("stderr_chars", 0),
                "_last_error": result.get("error", ""),
                "_last_workspace": result.get("workspace", ""),
            },
        }
        if tab_label:
            update_spec["tab_label"] = tab_label
        result["_update_tabs"] = [update_spec]

        result["past_action_summary"] = (
            f"terminal `{command}` -> exit {result.get('exit_code')} "
            f"(stdout {result.get('stdout_chars', 0)} chars, stderr {result.get('stderr_chars', 0)} chars)"
        )
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            cmd = params.get("command", "")
            code = result.get("exit_code")
            return (
                f"Executed `{cmd}` (exit {code}, "
                f"stdout {result.get('stdout_chars', 0)} chars, stderr {result.get('stderr_chars', 0)} chars)"
            )
        if result.get("error"):
            return f"Terminal failed: {result.get('error')}"
        return result.get("past_action_summary")
