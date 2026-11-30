"""Terminal app with a per-agent tunable execution policy.

The default (``mode=safe``) keeps the hardened v1 behavior: a read-only
allowlist, no shell, and a filesystem jail. Operators can tune the policy
through the per-agent app config:

* ``mode``: ``safe`` | ``extended`` | ``unrestricted``
* ``allowed_binaries``: replace the built-in safe allowlist
* ``extra_binaries``: add binaries to the allowlist
* ``allow_shell``: run through ``/bin/sh`` (pipes, redirection, chaining)
* ``sandbox_filesystem``: confine cwd and cat/ls path arguments to roots
* ``working_dir``: default cwd for commands
* ``max_output_chars`` / ``max_timeout_ms``: output and timeout caps

``mode=unrestricted`` accepts any binary, enables a real shell by default and
turns the path jail off. That is intentional: once arbitrary binaries (or a
shell) are allowed, argument-level path inspection can no longer be enforced —
an interpreter or shell can read any path itself. The effective policy is
reported in every result instead of pretending to sandbox it.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from typing import Any, Optional

from core.app.app_manager import AppHandler
from apps._lib.output import truncate_text
from apps._lib.path_guard import get_allowed_roots, resolve_fs_path

# Default safe allowlist: read-only inspection binaries, no interpreters.
DEFAULT_ALLOWED_BINARIES = frozenset({"echo", "ls", "pwd", "cat", "date", "whoami", "uname"})
# Binaries whose arguments name filesystem paths (issue #070 filesystem jail).
_FS_ARG_BINARIES = {"cat", "ls"}
# Steer the agent to the dedicated app for a job instead of a raw command.
_PREFERRED_APPS = {
    "cat": ("read_from_file", "read_from_file reads files with offset/max_chars paging"),
    "head": ("read_from_file", "read_from_file reads a bounded window with paging"),
    "tail": ("read_from_file", "read_from_file reads a bounded window with paging"),
    "ls": ("list_directory", "list_directory lists a directory with metadata and paging"),
    "find": ("file_search", "file_search finds files/directories by name pattern"),
    "grep": ("code_grep", "code_grep searches file contents by literal/regex"),
    "git": ("git", "the git app runs status/diff/log read-only and scoped commits"),
    "diff": ("text_diff", "text_diff diffs two texts or files"),
    "python3": ("python_sandbox", "python_sandbox runs short Python snippets under a sandbox"),
    "sed": ("edit_file", "edit_file makes targeted string replacements"),
}
_PREFER_LINES = (
    "  Prefer dedicated apps: read_from_file (cat/head/tail), list_directory (ls),",
    "  file_search (find), code_grep (grep), git (git), text_diff (diff),",
    "  python_sandbox (python3), edit_file (sed). Use terminal for system",
    "  inspection the dedicated apps do not cover (date, whoami, uname, pwd, echo).",
)

# Disallow shell metacharacters / chaining / redirection / subshells / newlines.
_FORBIDDEN_CHARS = re.compile(r"[;|&><`$(){}\\]|\n|\r")
_MODES = {"safe", "extended", "unrestricted"}
_DEFAULT_MAX_TIMEOUT_MS = 60000
_HARD_MAX_TIMEOUT_MS = 600000
_DEFAULT_MAX_OUTPUT_CHARS = 4000
_HARD_MAX_OUTPUT_CHARS = 200000
_DEFAULT_TIMEOUT_MS = 30000
_MAX_RENDER_LINES = 120
# (command chars, argv entries, chars per argument)
_SAFE_LIMITS = (1024, 32, 512)
_OPEN_LIMITS = (16384, 256, 8192)


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in {"1", "true", "yes", "on", "enable", "enabled"}:
            return True
        if s in {"0", "false", "no", "off", "disable", "disabled"}:
            return False
    return default


def _bounded_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(low, min(high, n))


def _split_names(value: Any) -> list[str]:
    """Accept a comma/space string or a list of names."""
    if value is None:
        return []
    if isinstance(value, str):
        return [p for p in re.split(r"[,\s]+", value.strip()) if p]
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            s = str(item).strip()
            if s:
                out.append(s)
        return out
    s = str(value).strip()
    return [s] if s else []


def _preferred_hint_fields(command: str) -> dict:
    """Return a soft steering hint toward the dedicated app for this binary."""
    try:
        argv = shlex.split(command or "")
    except ValueError:
        return {}
    if not argv:
        return {}
    spec = _PREFERRED_APPS.get(os.path.basename(argv[0]))
    if spec is None:
        return {}
    app_id, why = spec
    return {
        "preferred_app": app_id,
        "hint": f"Prefer the '{app_id}' app over this command: {why}.",
    }


def build_policy(app_config: Optional[dict] = None) -> dict:
    """Resolve the effective terminal policy from per-agent app config.

    ``mode`` supplies the preset; every knob can still be overridden
    explicitly. Invalid values fall back to the safe defaults.
    """
    cfg = app_config if isinstance(app_config, dict) else {}
    mode_raw = cfg.get("mode", cfg.get("execution_mode", "safe"))
    mode = str(mode_raw).strip().lower() if mode_raw is not None else "safe"
    if mode not in _MODES:
        mode = "safe"

    explicit = _split_names(cfg.get("allowed_binaries"))
    extra = _split_names(cfg.get("extra_binaries"))

    allowed: Optional[frozenset[str]]
    if mode == "unrestricted":
        allowed = None
    else:
        allowed = frozenset(explicit) if explicit else DEFAULT_ALLOWED_BINARIES
        if extra:
            allowed = frozenset(set(allowed) | set(extra))

    allow_shell = _as_bool(cfg.get("allow_shell"), mode == "unrestricted")
    sandbox = _as_bool(cfg.get("sandbox_filesystem"), mode != "unrestricted")

    notes: list[str] = []
    if allow_shell and sandbox:
        sandbox = False
    if allow_shell:
        notes.append(
            "allow_shell=true runs through /bin/sh: the binary allowlist only "
            "checks the first token and the filesystem path sandbox is disabled"
        )

    limits = _SAFE_LIMITS if mode == "safe" else _OPEN_LIMITS
    return {
        "mode": mode,
        "allowed_binaries": allowed,
        "allow_shell": allow_shell,
        "sandbox_filesystem": sandbox,
        "working_dir": str(cfg.get("working_dir") or "").strip(),
        "max_output_chars": _bounded_int(
            cfg.get("max_output_chars"), _DEFAULT_MAX_OUTPUT_CHARS, 1, _HARD_MAX_OUTPUT_CHARS
        ),
        "max_timeout_ms": _bounded_int(
            cfg.get("max_timeout_ms"), _DEFAULT_MAX_TIMEOUT_MS, 1, _HARD_MAX_TIMEOUT_MS
        ),
        "max_command_chars": limits[0],
        "max_args": limits[1],
        "max_arg_chars": limits[2],
        "notes": notes,
    }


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


def _validate_and_tokenize_command(
    command: str, policy: dict
) -> tuple[Optional[list[str]], Optional[str]]:
    if not command or not str(command).strip():
        return None, "Command is empty."
    if len(command) > policy["max_command_chars"]:
        return None, (
            f"Command is too long (max {policy['max_command_chars']} characters "
            f"in {policy['mode']} mode)."
        )
    if not policy["allow_shell"] and _FORBIDDEN_CHARS.search(command):
        return None, (
            "Command contains forbidden shell metacharacters or newlines "
            "(enable allow_shell or mode=unrestricted to use pipes/redirection)."
        )
    try:
        argv = shlex.split(command)
    except ValueError as e:
        return None, f"Command could not be safely tokenized: {e}"
    if not argv:
        return None, "Command is empty."
    if len(argv) > policy["max_args"]:
        return None, f"Too many arguments (max {policy['max_args']})."
    for arg in argv:
        if len(arg) > policy["max_arg_chars"]:
            return None, f"Argument too long (max {policy['max_arg_chars']} characters)."

    allowed = policy["allowed_binaries"]
    if allowed is not None:
        first = argv[0]
        if "/" in first or first.startswith("."):
            if first not in allowed:
                return None, (
                    "Command must use an allowed binary name without path "
                    "prefixes (or allowlist the exact path), e.g. 'ls' not '/bin/ls'."
                )
        if first not in allowed:
            return None, (
                f"Command '{first}' is not allowed in {policy['mode']} mode. "
                f"Allowed binaries: {', '.join(sorted(allowed))}. "
                "Tune the app config (mode=extended/unrestricted, allowed_binaries "
                "or extra_binaries) to allow more."
            )
        if (
            first == "date"
            and policy["sandbox_filesystem"]
            and _date_reads_file_operand(argv)
        ):
            return None, (
                "Command 'date' with a file operand (-f/--file or -r/--reference) "
                "is not allowed while the filesystem sandbox is on: it can read "
                "arbitrary host files outside the jail."
            )
    return argv, None


def _resolve_workspace(
    policy: dict, app_config: Optional[dict]
) -> tuple[Optional[str], Optional[str]]:
    """Resolve the child cwd under the effective policy."""
    raw = policy["working_dir"]
    if policy["sandbox_filesystem"]:
        roots = get_allowed_roots(app_config)
        base = next((r for r in roots if os.path.isdir(r)), None)
        if not raw:
            if base is None:
                return None, "No allowed workspace root exists."
            return base, None
        candidate = raw if os.path.isabs(raw) or raw.startswith("~") else os.path.join(
            base or os.getcwd(), raw
        )
        try:
            resolved = resolve_fs_path(
                candidate,
                app_config=app_config,
                must_exist=True,
                expect="dir",
            )
        except Exception as e:
            return None, f"Workspace confinement: {e}"
        return resolved, None

    candidate = os.path.expanduser(raw) if raw else os.getcwd()
    resolved = os.path.realpath(os.path.abspath(candidate))
    return resolved, None


def _confined_argv(
    argv: list[str],
    policy: dict,
    app_config: Optional[dict],
    cwd: str,
) -> tuple[Optional[list[str]], Optional[str]]:
    """Confine filesystem-path arguments to allowed roots when the jail is on."""
    if policy["allowed_binaries"] is None or not policy["sandbox_filesystem"]:
        return argv, None

    binary_name = os.path.basename(argv[0])
    if binary_name not in _FS_ARG_BINARIES:
        return argv, None

    confined = [argv[0]]
    end_of_options = False
    for arg in argv[1:]:
        if not end_of_options and (arg.startswith("-") or arg == "-"):
            # Options/stdin markers are not paths before `--`; cat/ls treat
            # them as flags. The `--` marker itself flips the rest to operands.
            if arg == "--":
                end_of_options = True
            confined.append(arg)
            continue
        # Issue #552: after `--`, GNU cat/ls treat every token as an operand,
        # even one starting with `-`. Resolve it like any other path and hand
        # the binary the absolute in-jail path, so a dash-prefixed operand can
        # never be parsed as an option and cannot skip the jail.
        candidate = arg if os.path.isabs(arg) or arg.startswith("~") else os.path.join(cwd, arg)
        try:
            resolved = resolve_fs_path(
                candidate,
                app_config=app_config,
                must_exist=False,
                allow_missing_leaf=True,
            )
        except Exception as e:
            return None, f"Filesystem confinement: {e}"
        confined.append(resolved)
    return confined, None


def _cap_output(s: str, max_chars: int) -> tuple[str, int, bool]:
    if not s:
        return "", 0, False
    total = len(s)
    capped, truncated, _ = truncate_text(s, max_chars=max_chars, marker="\n... [truncated]")
    return capped, total, truncated


def _error_result(
    command: str,
    error: str,
    policy: dict,
    workspace: Optional[str] = None,
) -> dict:
    return {
        "success": False,
        "command": command,
        "error": error,
        "stdout": "",
        "stderr": "",
        "exit_code": -1,
        "stdout_chars": 0,
        "stderr_chars": 0,
        "workspace": workspace or "",
        "mode": policy["mode"],
        "shell": policy["allow_shell"],
        "sandbox": policy["sandbox_filesystem"],
        "policy_notes": policy["notes"],
        **_preferred_hint_fields(command),
    }


def execute_command(
    command: str,
    timeout_ms: int = _DEFAULT_TIMEOUT_MS,
    app_config: Optional[dict] = None,
) -> dict:
    command = "" if command is None else str(command)
    policy = build_policy(app_config)

    timeout_ms = _bounded_int(
        timeout_ms, _DEFAULT_TIMEOUT_MS, 1, policy["max_timeout_ms"]
    )

    if len(command) > policy["max_command_chars"]:
        return _error_result(
            command,
            f"Command is too long (max {policy['max_command_chars']} characters "
            f"in {policy['mode']} mode).",
            policy,
        )

    workspace, workspace_error = _resolve_workspace(policy, app_config)
    if workspace_error:
        return _error_result(command, workspace_error, policy)

    if policy["allow_shell"]:
        argv: Optional[list[str]] = None
        run_target: Any = command
    else:
        argv, err = _validate_and_tokenize_command(command, policy)
        if err:
            return _error_result(command, err, policy, workspace)
        argv, err = _confined_argv(argv, policy, app_config, workspace)
        if err:
            return _error_result(command, err, policy, workspace)
        run_target = argv

    if not os.path.isdir(workspace):
        return _error_result(
            command, f"Working directory does not exist: {workspace}", policy, workspace
        )

    try:
        timeout_seconds = timeout_ms / 1000.0
        result = subprocess.run(
            run_target,
            shell=policy["allow_shell"],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            cwd=workspace,
        )
        max_chars = policy["max_output_chars"]
        stdout, stdout_chars, stdout_truncated = _cap_output(result.stdout or "", max_chars)
        stderr, stderr_chars, stderr_truncated = _cap_output(result.stderr or "", max_chars)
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
            "workspace": workspace,
            "mode": policy["mode"],
            "shell": policy["allow_shell"],
            "sandbox": policy["sandbox_filesystem"],
            "policy_notes": policy["notes"],
            **_preferred_hint_fields(command),
        }
    except subprocess.TimeoutExpired:
        return _error_result(
            command, f"Command timed out after {timeout_ms}ms", policy, workspace
        )
    except FileNotFoundError as e:
        return _error_result(command, f"Command not found: {e}", policy, workspace)
    except OSError as e:
        return _error_result(command, str(e), policy, workspace)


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
    mode = params.get("_last_mode")
    shell = params.get("_last_shell")
    sandbox = params.get("_last_sandbox")
    hint = params.get("_last_hint") or ""

    if command is not None:
        lines.append(f"  $ {command}")
        if mode:
            flags = []
            if shell:
                flags.append("shell")
            if sandbox is False:
                flags.append("no fs jail")
            suffix = f" ({', '.join(flags)})" if flags else ""
            lines.append(f"  Mode: {mode}{suffix}")
        if workspace:
            lines.append(f"  Workspace: {workspace}")
        if hint:
            lines.append(f"  {hint}")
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
        lines.append("  Policy is tunable per agent: mode safe | extended | unrestricted.")
        lines.append("")
        lines.extend(_PREFER_LINES)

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
        timeout = params.get("timeout", _DEFAULT_TIMEOUT_MS)
        result = execute_command(
            command,
            timeout_ms=timeout,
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
                "_last_mode": result.get("mode", "safe"),
                "_last_shell": result.get("shell", False),
                "_last_sandbox": result.get("sandbox", True),
                "_last_hint": result.get("hint", ""),
            },
        }
        if tab_label:
            update_spec["tab_label"] = tab_label
        result["_update_tabs"] = [update_spec]

        result["past_action_summary"] = (
            f"terminal[{result.get('mode', 'safe')}] `{command}` -> exit "
            f"{result.get('exit_code')} (stdout {result.get('stdout_chars', 0)} "
            f"chars, stderr {result.get('stderr_chars', 0)} chars)"
        )
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            cmd = params.get("command", "")
            code = result.get("exit_code")
            mode = result.get("mode", "safe")
            return (
                f"Executed `{cmd}` in {mode} mode (exit {code}, "
                f"stdout {result.get('stdout_chars', 0)} chars, stderr {result.get('stderr_chars', 0)} chars)"
            )
        if result.get("error"):
            return f"Terminal failed: {result.get('error')}"
        return result.get("past_action_summary")
