"""Terminal app with a per-agent tunable execution policy.

The default (``mode=safe``) keeps the hardened v1 behavior: a read-only
allowlist, no shell, and a filesystem jail. Operators can tune the policy
through the per-agent app config:

* ``mode``: ``safe`` | ``extended`` | ``unrestricted``
* ``allowed_binaries``: replace the built-in safe allowlist
* ``extra_binaries``: add binaries to the allowlist
* ``allow_shell``: run through ``/bin/sh`` (pipes, redirection, chaining)
* ``sandbox_filesystem``: confine path arguments to roots
* ``working_dir``: default cwd for commands
* ``max_output_chars`` / ``max_timeout_ms``: output and timeout caps

Independent of the mode, every child gets a minimal environment (no host
secrets), ``stdin`` is ``/dev/null`` (an allowlisted ``cat -`` can never read
the operator's TTY), output is capped per stream and per rendered line, and the
child runs in its own process group so a timeout or a backgrounded descendant
is killed as a tree rather than left running.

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
import signal
import subprocess
import sys
from typing import Any, Optional

from core.app.app_manager import AppHandler
from apps._lib.path_guard import get_allowed_roots, resolve_fs_path

# Default safe allowlist: read-only inspection binaries, no interpreters.
# Windows has no /bin: the POSIX names (ls, cat, pwd, echo, ...) are cmd
# builtins there and cannot be spawned with shell=False (WinError 2), so the
# Windows default names the portable read-only executables that actually exist.
_UNIX_SAFE_BINARIES = frozenset({"echo", "ls", "pwd", "cat", "date", "whoami", "uname"})
_WINDOWS_SAFE_BINARIES = frozenset({"where", "whoami", "hostname"})
DEFAULT_ALLOWED_BINARIES = (
    _WINDOWS_SAFE_BINARIES if sys.platform == "win32" else _UNIX_SAFE_BINARIES
)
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
# A command may print this much per stream before it is stopped. Only the two
# ends of it are ever held (issue #305).
_MAX_DRAIN_CHARS = 5_000_000
_READ_CHARS = 8192
# Issue #468: a single stdout line must not be re-paid in full on every context
# rebuild. The stream cap bounds total chars; this bounds each rendered line.
_RENDER_LINE_CHARS = 300
_RENDER_LINE_MARKER = " ... [line truncated]"
# Issue #431: the child gets a minimal environment, never the host os.environ.
_TERMINAL_ENV_KEYS = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM")
# Issue #556: shells/interpreters/wrappers can execute arbitrary programs from
# one argv token, so they cannot be confined by argument-level path inspection.
_JAIL_INCOMPATIBLE_BINARIES = frozenset({
    "sh", "bash", "dash", "zsh", "ksh", "fish", "csh", "tcsh",
    "python", "python2", "python3", "perl", "ruby", "node", "nodejs",
    "php", "lua", "tclsh", "busybox", "awk", "gawk", "mawk", "nawk",
    "env", "xargs", "nice", "nohup", "timeout", "stdbuf", "sudo", "doas",
    # Issue #345/#556: build runners execute recipes/scripts/plug-ins, so
    # they read/write/execute outside any argument-level inspection. They run
    # in mode=unrestricted (jail honestly reported as off), never jailed.
    "make", "cmake", "ninja", "npm", "yarn", "pnpm", "pip", "pipx",
    "poetry", "uv", "cargo", "go", "rustc", "gradle", "mvn", "ant",
    "pytest", "tox", "nox", "bundle", "rake", "dotnet",
})
# Issue #454: binaries whose non-flag tokens may name filesystem paths. Every
# path-like token is resolved through the shared guard; binaries outside this
# set are denied when they carry a path-like token, so `extra_binaries` cannot
# claim the jail while passing an operand straight through.
_PATH_ARG_BINARIES = frozenset({
    "cat", "ls", "head", "tail", "grep", "egrep", "fgrep", "sed", "find",
    "awk", "gawk", "mawk", "wc", "sort", "uniq", "nl", "cut", "tr", "tee",
    "stat", "file", "du", "xxd", "od", "strings", "diff", "cmp", "readlink",
    "realpath", "basename", "dirname", "md5sum", "sha1sum", "sha256sum",
    "base64", "gzip", "gunzip", "zcat", "less", "more", "jq", "yq",
})
# (command chars, argv entries, chars per argument)
_SAFE_LIMITS = (1024, 32, 512)
_OPEN_LIMITS = (16384, 256, 8192)


def _child_env() -> dict[str, str]:
    """Minimal child environment; host secrets stay out of the terminal (#431)."""
    env = {key: os.environ[key] for key in _TERMINAL_ENV_KEYS if key in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env.setdefault("LANG", "C.UTF-8")
    return env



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
    sandbox_requested = _as_bool(cfg.get("sandbox_filesystem"), mode != "unrestricted")

    notes: list[str] = []
    if allow_shell:
        notes.append(
            "allow_shell=true runs through /bin/sh: the binary allowlist only "
            "checks the first token and the filesystem path sandbox is disabled"
        )
    # Issue #425: never report a jail that is not applied. A shell or
    # unrestricted mode admits binaries whose file access cannot be confined by
    # argument inspection, so the flag is forced off and reported truthfully.
    sandbox = sandbox_requested and not allow_shell and allowed is not None
    if sandbox_requested and not sandbox and not allow_shell:
        notes.append(
            "sandbox_filesystem=true cannot be enforced in mode=unrestricted: "
            "the filesystem jail is off"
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

    # Issues #424/#556: both guards key on the basename, because an
    # exact-path allowlist entry (`/usr/bin/date`, `/bin/bash`) must not skip
    # them. Interpreters cannot be confined by inspection, and `date -f/-r`
    # reads an arbitrary file, so both are refused while the jail is on.
    if policy["sandbox_filesystem"]:
        binary_name = os.path.basename(argv[0])
        if binary_name in _JAIL_INCOMPATIBLE_BINARIES:
            return None, (
                f"Command '{binary_name}' is a shell, interpreter or wrapper and "
                "cannot be confined while sandbox_filesystem=true. Use "
                "mode=unrestricted (which reports the jail as off) for that."
            )
        if binary_name == "date" and _date_reads_file_operand(argv):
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


def _looks_like_path(token: str, cwd: str) -> bool:
    """True when a non-option token can name a filesystem path."""
    if not token or token in {"-", "--"}:
        return False
    if token.startswith(("/", "~", ".")):
        return True
    if "/" in token:
        return os.path.exists(os.path.join(cwd, token))
    return os.path.exists(os.path.join(cwd, token))


def _confined_argv(
    argv: list[str],
    policy: dict,
    app_config: Optional[dict],
    cwd: str,
) -> tuple[Optional[list[str]], Optional[str]]:
    """Confine filesystem-path arguments to allowed roots when the jail is on.

    Issue #454: confinement is no longer limited to ``cat``/``ls``. Every
    path-like token of a known path-taking binary is resolved through the
    shared guard; a binary outside that table is denied when it carries a
    path-like token (the jail cannot truthfully be claimed for it), and a
    path embedded in an option is refused outright.
    """
    if not policy["sandbox_filesystem"]:
        return argv, None

    binary_name = os.path.basename(argv[0])
    path_binary = binary_name in _PATH_ARG_BINARIES
    confined = [argv[0]]
    end_of_options = False
    for arg in argv[1:]:
        if not end_of_options and (arg.startswith("-") or arg == "-"):
            # Options/stdin markers are not paths before `--`; cat/ls treat
            # them as flags. The `--` marker itself flips the rest to operands.
            if arg == "--":
                end_of_options = True
            elif "/" in arg or "~" in arg:
                return None, (
                    f"Filesystem confinement: option {arg!r} embeds a path, "
                    "which the jail cannot resolve safely."
                )
            confined.append(arg)
            continue
        # Issue #552: after `--`, GNU cat/ls treat every token as an operand,
        # even one starting with `-`. Resolve it like any other path and hand
        # the binary the absolute in-jail path, so a dash-prefixed operand can
        # never be parsed as an option and cannot skip the jail.
        looks_path = end_of_options or _looks_like_path(arg, cwd)
        if not path_binary and ("/" in arg or arg.startswith("~")):
            # A scheme such as `file:///etc/passwd` is not an existing path
            # relative to cwd, but the unconfined binary could still open it.
            looks_path = True
        if looks_path:
            if not path_binary:
                # An unknown binary with a path-like operand would escape the
                # jail. Fail closed rather than return an unconfined argv
                # while claiming sandbox=true (#454).
                return None, (
                    f"Filesystem confinement: the jail cannot inspect path "
                    f"arguments for '{binary_name}'. Use a dedicated app, or "
                    "mode=unrestricted."
                )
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
            continue
        confined.append(arg)
    return confined, None


class _Ends:
    """The beginning and the end of a stream, however long it gets.

    What went wrong is usually said last, so the middle is what is left out
    (as Codex does, https://github.com/openai/codex, Apache-2.0).
    """

    def __init__(self, size: int) -> None:
        self.size = max(1, size)
        self.total = 0
        self._head = ""
        self._tail = ""

    def add(self, chunk: str) -> None:
        self.total += len(chunk)
        room = self.size - len(self._head)
        self._head += chunk[:room]
        self._tail = (self._tail + chunk[room:])[-self.size:]

    @property
    def truncated(self) -> bool:
        return self.total > self.size

    def text(self) -> str:
        if not self.truncated:
            return self._head
        stopped = "; the command was stopped" if self.total > _MAX_DRAIN_CHARS else ""
        marker = f"\n... [truncated] ({self.total} chars in all{stopped})\n"
        room = max(0, self.size - len(marker))
        first = room // 3
        last = (self._head + self._tail)[first - room:] if room else ""
        return (self._head[:first] + marker + last)[: self.size]


def _communicate_bounded(
    proc: Any,
    pgid: int,
    max_chars: int,
    timeout_seconds: float,
) -> tuple[_Ends, _Ends, bool]:
    """Read both streams to their end and keep only their ends (issue #305).

    `communicate()` buffers both streams to EOF in parent RAM before any cap
    is applied, so `cat` on a multi-MB in-jail file OOMs the shared service.
    Here two reader threads hold at most twice `max_chars` each. They go on
    reading past that, because a command whose pipe is full waits for ever;
    after `_MAX_DRAIN_CHARS` the whole process group is killed instead.
    Returns (stdout, stderr, timed_out).
    """
    import threading

    kept = (_Ends(max_chars), _Ends(max_chars))

    def _read(ends: _Ends, stream: Any) -> None:
        try:
            while chunk := stream.read(_READ_CHARS):
                ends.add(chunk)
                if ends.total > _MAX_DRAIN_CHARS:
                    _kill_process_group(pgid, proc)
                    return
        except Exception:
            pass

    readers = [
        (threading.Thread(target=_read, args=(ends, stream), daemon=True), stream)
        for ends, stream in zip(kept, (proc.stdout, proc.stderr))
    ]
    for thread, _ in readers:
        thread.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
    # Reap the group BEFORE joining the readers, also when the direct child is
    # done. A descendant holding a pipe open must neither keep the result
    # hostage (issue #467) nor stall the join below — and a thread blocked on
    # read() wakes as soon as the group dies and the pipes close.
    _kill_process_group(pgid, proc)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    for thread, stream in readers:
        thread.join(timeout=2 if timed_out else 5)
        if thread.is_alive():
            continue  # closing a stream that is being read would wait for it
        try:
            stream.close()
        except Exception:
            pass
    return kept[0], kept[1], timed_out


def _cap_render_line(line: str, width: int = _RENDER_LINE_CHARS) -> str:
    """Bound one rendered line (issue #468)."""
    if len(line) <= width:
        return line
    return line[:width] + _RENDER_LINE_MARKER


# Issue #274: request-echo line cap for the `$ <command>` echo.
_MAX_REQUEST_LINE = 200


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


def _kill_process_group(pgid: int, proc: Any) -> None:
    """Kill every process in the child's session/group (issue #467).

    ``subprocess.run(timeout=...)`` kills only the direct child, leaving
    backgrounded descendants alive. The child is spawned with
    ``start_new_session=True`` so its pid is the group id; killpg reaps the
    whole tree. Missing groups (the normal case after a short command) are
    ignored. Windows has no such groups; there the tree below the child is
    ended, as long as the child itself still runs.
    """
    if os.name == "nt":
        if proc.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
                )
            except (OSError, subprocess.SubprocessError):
                proc.kill()
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except (ProcessLookupError, OSError):
            pass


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
        proc = subprocess.Popen(
            run_target,
            shell=policy["allow_shell"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            cwd=workspace,
            env=_child_env(),
            start_new_session=True,
        )
        try:
            pgid = os.getpgid(proc.pid)
        except (AttributeError, ProcessLookupError, PermissionError, OSError):
            pgid = proc.pid  # AttributeError: Windows has no process groups
        out, err_out, timed_out = _communicate_bounded(
            proc, pgid, policy["max_output_chars"], timeout_seconds
        )
        printed = {
            "stdout": out.text(),
            "stderr": err_out.text(),
            "stdout_chars": out.total,
            "stderr_chars": err_out.total,
        }
        if timed_out:
            result = _error_result(
                command,
                f"Command timed out after {timeout_ms}ms "
                "(process group killed; no child left running)",
                policy,
                workspace,
            )
            result["timed_out"] = True
            result["process_group_killed"] = True
            result.update(printed)
            return result
        return {
            "success": True,
            "command": command,
            **printed,
            "exit_code": proc.returncode,
            "stdout_truncated": out.truncated,
            "stderr_truncated": err_out.truncated,
            "workspace": workspace,
            "mode": policy["mode"],
            "shell": policy["allow_shell"],
            "sandbox": policy["sandbox_filesystem"],
            "policy_notes": policy["notes"],
            **_preferred_hint_fields(command),
        }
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
        # Issue #274: the model-supplied command is re-rendered verbatim on
        # every rebuild. Cap the echoed line; the full command stays in params.
        lines.append(f"  $ {_cap_render_line(str(command), _MAX_REQUEST_LINE)}")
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
            more = len(stream_lines) - 8
            lines.append("")
            lines.append(f"  {name}:")
            for line in stream_lines[:3] if more > 0 else stream_lines:
                lines.append(f"    {_cap_render_line(line)}")
            if more > 0:
                lines.append(f"    ... ({more} more lines in execute result)")
                for line in stream_lines[-5:]:
                    lines.append(f"    {_cap_render_line(line)}")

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
