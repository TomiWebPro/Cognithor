from __future__ import annotations

import re
import shlex
import subprocess
from typing import Optional

from core.app.app_manager import AppHandler
from apps._lib.output import truncate_text

# Minimal safe allowlist policy: bare binaries only, no general-purpose interpreters.
ALLOWED_BINARIES = {"echo", "ls", "pwd", "cat", "date", "whoami", "uname"}
# Disallow shell metacharacters / chaining / redirection / subshells / newlines.
_FORBIDDEN_CHARS = re.compile(r"[;|&><`$(){}\\]|\n|\r")
_MAX_TIMEOUT_MS = 60000
_MAX_OUTPUT_CHARS = 4000
_MAX_RENDER_LINES = 120
_MAX_COMMAND_CHARS = 1024
_MAX_ARGS = 32
_MAX_ARG_CHARS = 512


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
    return argv, None


def _cap_output(s: str) -> tuple[str, int, bool]:
    if not s:
        return "", 0, False
    total = len(s)
    capped, truncated, _ = truncate_text(s, max_chars=_MAX_OUTPUT_CHARS, marker="\n... [truncated]")
    return capped, total, truncated


def execute_command(command: str, timeout_ms: int = 30000) -> dict:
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
    try:
        timeout_seconds = timeout_ms / 1000.0
        result = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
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

    if command is not None:
        lines.append(f"  $ {command}")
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
        result = execute_command(command, timeout_ms=int(timeout))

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
