from __future__ import annotations

import ast
import math
import os
import re
import shutil
import subprocess
import sys
from typing import Optional

from apps._lib.output import truncate_lines, truncate_text, mark_truncated
from apps._lib.results import failure_result
from apps._lib.interface import action_summary
from core.app.app_manager import AppHandler

_APP_ID = "python_sandbox"

_DEFAULT_TIMEOUT_MS = 3000
_MAX_TIMEOUT_MS = 30000
_DEFAULT_MAX_TIMEOUT_MS = 10000
_DEFAULT_MAX_OUTPUT_CHARS = 8000
_MAX_MAX_OUTPUT_CHARS = 16000
_DEFAULT_MAX_LINES = 50
_MAX_LINES = 200
_SANDBOX_MEMORY_BYTES = 256 * 1024 * 1024

# Minimal child environment (issue #099): the gadget family can read
# os.environ once it reaches any loaded module, and environ may carry host
# secrets (tokens, keys). The child needs nothing from the environment
# (-I -S ignores most of it; UTF-8 mode is on), so scrub to a fixed minimum.
_SANDBOX_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}

# Calls that can only be used for sandbox escape: getattr/setattr/delattr drive
# the introspection gadgets, eval/exec/compile/__import__ rebuild code or fetch
# modules outside the import hook, breakpoint drops into pdb. None of them can
# appear in legitimate calculator-style snippets.
_BLOCKED_CALL_NAMES = frozenset({
    "getattr", "setattr", "delattr",
    "eval", "exec", "compile", "__import__", "breakpoint",
    "_getframe", "_current_frames",
})
# Attribute callees that turn a plain string into a real attribute lookup or
# invoke an arbitrary callable (issue #213): the bypass used
# operator.attrgetter to sidestep the ast.Name-only gate.
_BLOCKED_ATTR_CALLEES = frozenset({"attrgetter", "itemgetter", "methodcaller"}) | _BLOCKED_CALL_NAMES
# Dunder-looking *string literals* are the #213 gadget payload — the old gate
# only inspected ast.Attribute nodes, so ag("__globals__") passed straight through.
_DUNDER_STRING_RE = re.compile(r"^__.*__$")
# Issue #362: frame/global introspection does not need a dunder name. A
# generator or coroutine exposes `gi_frame`/`cr_frame`/`ag_frame`, and a frame's
# `f_globals`/`f_locals`/`f_builtins` reach the trusted runner namespace (which
# is how `_deny.__code__` was swapped). The user snippet runs through
# `exec(code, ns, ns)`, but these names are never needed by calculator-style
# code, so refuse them statically as well.
_BLOCKED_ATTR_NAMES = frozenset({
    "gi_frame", "gi_code", "cr_frame", "cr_code", "ag_frame", "ag_code",
    "f_globals", "f_locals", "f_builtins", "f_back", "f_code", "f_trace",
    "tb_frame", "tb_next", "co_code", "co_consts", "co_names", "co_freevars",
})


def _check_code_policy(code: str) -> Optional[str]:
    """Parent-side static gate (issue #099).

    Auditing alone cannot stop introspection gadgets: os.open/os.read raise no
    audit event, so once `().__class__.__base__.__subclasses__()` reaches an
    already-loaded module the file read succeeds. Block the traversal itself:
    any dunder attribute access, plus calls that rebuild attribute access or
    code objects. Returns an error message, or None when the code may run.
    """
    try:
        tree = ast.parse(code, "<python_sandbox>", "exec")
    except SyntaxError as exc:
        return f"Syntax error: {exc}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("__") and attr.endswith("__"):
                return (
                    f"Blocked: dunder attribute {attr!r} is not allowed "
                    "in python_sandbox (introspection escape)"
                )
            if attr in _BLOCKED_ATTR_NAMES:
                return (
                    f"Blocked: attribute {attr!r} is not allowed "
                    "in python_sandbox (frame introspection escape)"
                )
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _BLOCKED_CALL_NAMES:
                return (
                    f"Blocked: {func.id}(...) is not allowed "
                    "in python_sandbox (introspection escape)"
                )
            if isinstance(func, ast.Attribute) and func.attr in _BLOCKED_ATTR_CALLEES:
                return (
                    f"Blocked: {func.attr}(...) is not allowed "
                    "in python_sandbox (introspection escape)"
                )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _DUNDER_STRING_RE.match(node.value):
                return (
                    f"Blocked: dunder string {node.value!r} is not allowed "
                    "in python_sandbox (introspection escape)"
                )
    return None

# Trusted runner. Executed in an isolated (-I -S -B) child interpreter with
# resource limits. User code is read from stdin and runs with restricted builtins.
#
# Hardening (issue #099): restricted builtins + import hook alone cannot stop
# object-introspection gadgets (`().__class__.__base__.__subclasses__()` reaches
# already-loaded modules such as os, and os.open/os.read raise NO audit event),
# so this runner layers three independent controls:
#   1. Parent-side AST gate (see _check_code_policy): rejects dunder attribute
#      access and getattr/eval/exec/compile calls before the child even spawns.
#   2. sys.addaudithook deny-list below: backstop for anything that slips past
#      (1) — file opens outside the stdlib, any post-startup import, runtime
#      compile, socket/subprocess/ctypes/os.* activity. All _ALLOWED modules
#      are pre-imported BEFORE the hook installs, so legit `import math` hits
#      sys.modules and fires no event, while every uncached import is denied.
#   3. The parent passes a scrubbed minimal env, so even repr-only leaks
#      (e.g. via "...".format attribute traversal, which can only yield strings)
#      expose no host secrets.
_RUNNER = r'''
import sys, builtins, io, contextlib, importlib
try:
    import resource
except ImportError:  # Windows: no POSIX rlimits; the parent timeout still bounds wall-clock
    resource = None

cpu = int(sys.argv[1]) if len(sys.argv) > 1 else 1
mem = int(sys.argv[2]) if len(sys.argv) > 2 else (256 * 1024 * 1024)

def _limit(res_id, soft, hard=None):
    if res_id is None or resource is None:
        return
    try:
        resource.setrlimit(res_id, (soft, hard if hard is not None else soft))
    except Exception:
        pass

if resource is not None:
    _limit(resource.RLIMIT_CPU, cpu, cpu + 1)
    _limit(resource.RLIMIT_AS, mem)
    _limit(resource.RLIMIT_FSIZE, 0)
    _limit(resource.RLIMIT_CORE, 0)
    _limit(getattr(resource, "RLIMIT_NPROC", None), 0, 0)

_ALLOWED = {
    "math", "json", "re", "itertools", "functools", "collections",
    "datetime", "decimal", "string", "textwrap", "heapq", "bisect", "copy",
}
# Issue #362: `statistics` and `fractions` import `sys` into their module
# namespace. `statistics.sys._getframe(1)` reached the trusted runner globals
# and neutralized `_deny`; do not expose any module that carries `sys`, frames
# or runner globals. Pre-importing happens below, before the audit hook.
_real_import = builtins.__import__
def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level or name.split(".")[0] not in _ALLOWED:
        raise ImportError("module %r is not allowed in python_sandbox" % name)
    return _real_import(name, globals, locals, fromlist, level)

_SAFE_NAMES = (
    "abs", "all", "any", "bin", "bool", "bytearray", "bytes", "callable", "chr",
    "complex", "dict", "divmod", "enumerate", "filter", "float", "format",
    "frozenset", "hash", "hex", "int", "isinstance", "issubclass", "iter", "len",
    "list", "map", "max", "min", "next", "object", "oct", "ord", "pow", "print",
    "range", "repr", "reversed", "round", "set", "slice", "sorted", "str", "sum",
    "tuple", "type", "zip", "dir", "True", "False", "None", "__build_class__",
    "Exception", "BaseException", "ValueError", "TypeError", "KeyError",
    "IndexError", "ZeroDivisionError", "NameError", "RuntimeError", "StopIteration",
    "AssertionError", "ImportError", "OverflowError", "AttributeError",
    "ArithmeticError", "LookupError", "OSError", "Warning", "ExceptionGroup",
)
_SAFE = {name: getattr(builtins, name) for name in _SAFE_NAMES if hasattr(builtins, name)}
_SAFE["__import__"] = _safe_import

# Pre-import every allowed module (plus transitive deps) BEFORE the audit hook
# below is installed, so legit imports are served from sys.modules silently.
for _mod in sorted(_ALLOWED):
    try:
        importlib.import_module(_mod)
    except Exception:
        pass

import os as _os
_LIB_PATHS = frozenset(
    _os.path.realpath(p) for p in sys.path if isinstance(p, str) and p
)
# Snapshot the trusted realpath function, separator and path set into the
# function's default arguments (issue #213). A snippet that reaches the real
# builtins can no longer monkeypatch os.path.realpath to make every path look
# "under the stdlib" — the containment decision reads only these frozen values.
def _under_lib(path, _realpath=_os.path.realpath, _sep=_os.sep, _lib_paths=_LIB_PATHS):
    try:
        rp = _realpath(path)
    except Exception:
        return False
    return any(rp == lp or rp.startswith(lp + _sep) for lp in _lib_paths)
_realpath_snapshot = _os.path.realpath

def _deny(event, args):
    if event == "open":
        try:
            path, mode = args[0], args[1]
        except Exception:
            raise RuntimeError("sandbox: file access is blocked")
        if isinstance(path, str) and mode == "r" and _under_lib(path):
            return
        raise RuntimeError("sandbox: file access outside the standard library is blocked")
    if event == "import":
        raise RuntimeError("sandbox: import of %r is not allowed" % (args[0],))
    if event == "compile":
        raise RuntimeError("sandbox: runtime code compilation is blocked")
    if event == "os.listdir":
        try:
            target = args[0]
        except Exception:
            raise RuntimeError("sandbox: directory listing is blocked")
        if isinstance(target, str) and _under_lib(target):
            return
        raise RuntimeError("sandbox: directory listing is blocked")
    head = event.split(".")[0]
    if head in ("socket", "subprocess", "ctypes", "signal", "pty", "mmap") or head == "os":
        raise RuntimeError("sandbox: %s is blocked" % event)
    if event == "pickle.find_class":
        raise RuntimeError("sandbox: pickle globals are blocked")

code = sys.stdin.read()
# Compile BEFORE installing the hook: the runner's own compile must not trip
# the runtime-compile deny rule that guards user code below.
compiled = compile(code, "<python_sandbox>", "exec")
sys.addaudithook(_deny)

# Issue #362: snapshot the live hook object, its code and globals. Replacing
# `_deny.__code__` (the observed bypass) is detected below; the OS jail is the
# actual containment boundary (see execute_python).
_hook_obj = _deny
_hook_code = _deny.__code__
_hook_globals = _deny.__globals__
_builtins_snapshot = tuple(
    getattr(builtins, name) for name in (
        "open", "__import__", "exec", "eval", "compile",
        "getattr", "setattr", "delattr",
    )
)
# The snippet never needs these names; dropping them from the runner globals
# removes gadgets from any frame/global access that slips past the AST gate.
del builtins, importlib, resource

buf = io.StringIO()
ns = {"__builtins__": _SAFE, "__name__": "__python_sandbox__"}
failed = False
with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
    try:
        exec(compiled, ns, ns)
    except BaseException as exc:
        failed = True
        buf.write("\n[sandbox error] %s: %s" % (type(exc).__name__, exc))
# Post-exec integrity check (issues #213/#362): if the snippet reached the real
# builtins and mutated them, os.path.realpath, or the registered audit hook,
# do not report a clean success.
_mutated = (
    ns.get("__builtins__") is not _SAFE
    or _os.path.realpath is not _realpath_snapshot
    or _deny is not _hook_obj
    or _hook_obj.__code__ is not _hook_code
    or _hook_obj.__globals__ is not _hook_globals
    or _builtins_snapshot != tuple(
        getattr(__builtins__, name) for name in (
            "open", "__import__", "exec", "eval", "compile",
            "getattr", "setattr", "delattr",
        )
    )
)
if _mutated:
    failed = True
    buf.write("\n[sandbox error] sandbox policy was modified during execution")
sys.stdout.write(buf.getvalue())
sys.stdout.flush()
if failed:
    sys.exit(3)
'''


# Issue #362: the in-process audit hook is defence in depth, not a containment
# boundary. Where bubblewrap is available, the child runs in an OS-enforced
# jail: read-only host view (only the interpreter's lib/prefix and executable),
# no network, dropped capabilities, private PID/IPC/UTS namespaces, no host
# /home or repo data, and writes confined to a tmpfs /tmp. `/bin` and
# `/usr/bin` are not exposed, so a hook bypass cannot exec host binaries. When
# bwrap is unavailable the audit-hook path is used and `result["isolation"]`
# says so.
_BWRAP_OK: Optional[bool] = None


def _bwrap_binds() -> list[str]:
    """Read-only bind set for the jail: interpreter libs/prefix + executable."""
    candidates: list[str] = [
        "/usr/lib", "/usr/lib64", "/lib", "/lib64",
        "/usr/local/lib", "/usr/local/lib64",
    ]
    for prefix in (getattr(sys, "base_prefix", ""), getattr(sys, "prefix", "")):
        if prefix and prefix not in ("/", "/usr") and not prefix.startswith("/usr/"):
            candidates.append(prefix)
    executable = os.path.realpath(sys.executable)
    candidates.extend([sys.executable, executable])

    binds: list[str] = []
    seen: set[str] = set()
    for path in candidates:
        if not path or path in seen or not os.path.exists(path):
            continue
        seen.add(path)
        binds.extend(["--ro-bind", path, path])
    return binds


def _bwrap_command(inner: list[str]) -> list[str]:
    """Wrap *inner* in bubblewrap, or return it unchanged when unavailable."""
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return inner
    args = [bwrap, *_bwrap_binds()]
    args += [
        "--proc", "/proc",
        "--dev", "/dev",
        "--tmpfs", "/tmp",
        "--unshare-all",
        "--cap-drop", "ALL",
        "--die-with-parent",
        "--new-session",
        "--chdir", "/tmp",
    ]
    return args + inner


def _bwrap_supported() -> bool:
    """Probe the exact jail once; cache the answer for the process lifetime."""
    global _BWRAP_OK
    if _BWRAP_OK is not None:
        return _BWRAP_OK
    bwrap = shutil.which("bwrap")
    if not bwrap:
        _BWRAP_OK = False
        return False
    probe = [sys.executable, "-I", "-S", "-B", "-c", "print('ok')"]
    try:
        proc = subprocess.run(
            _bwrap_command(probe),
            shell=False, capture_output=True, text=True, timeout=5,
            env=_SANDBOX_ENV,
        )
        _BWRAP_OK = proc.returncode == 0 and proc.stdout.strip() == "ok"
    except Exception:
        _BWRAP_OK = False
    return _BWRAP_OK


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


def _fail(error: str, **extra) -> dict:
    result = failure_result("python_sandbox", error,
                            defaults={"stdout": "", "exit_code": -1, "timed_out": False,
                                      "truncated": False, "lines": 0, "chars": 0, **extra},
                            summary=f"python_sandbox failed: {error}")
    return result


def execute_python(
    code,
    timeout_ms=None,
    max_lines=_DEFAULT_MAX_LINES,
    max_chars=None,
    confirm=False,
    app_config=None,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    if not isinstance(code, str) or not code.strip():
        return _fail("'code' is required")

    policy_error = _check_code_policy(code)
    if policy_error:
        return _fail(policy_error)

    max_timeout_ms = _coerce_int(
        cfg.get("max_timeout_ms", _DEFAULT_MAX_TIMEOUT_MS),
        _DEFAULT_MAX_TIMEOUT_MS, 1, _MAX_TIMEOUT_MS,
    )
    default_timeout_ms = _coerce_int(
        cfg.get("default_timeout_ms", _DEFAULT_TIMEOUT_MS),
        _DEFAULT_TIMEOUT_MS, 1, max_timeout_ms,
    )
    if timeout_ms in (None, ""):
        timeout_ms = default_timeout_ms
    timeout_ms = _coerce_int(timeout_ms, default_timeout_ms, 1, max_timeout_ms)

    hard_chars = _coerce_int(
        cfg.get("max_output_chars", _DEFAULT_MAX_OUTPUT_CHARS),
        _DEFAULT_MAX_OUTPUT_CHARS, 1, _MAX_MAX_OUTPUT_CHARS,
    )
    if max_chars in (None, ""):
        max_chars = min(_DEFAULT_MAX_OUTPUT_CHARS, hard_chars)
    max_chars = _coerce_int(max_chars, _DEFAULT_MAX_OUTPUT_CHARS, 1, hard_chars)
    max_lines = _coerce_int(max_lines, _DEFAULT_MAX_LINES, 1, _MAX_LINES)

    if not _as_bool(confirm):
        return _fail(
            "Code execution is a state change: set confirm=true to proceed",
            timeout_ms=timeout_ms, max_lines=max_lines, max_chars=max_chars,
        )

    cpu_seconds = max(1, math.ceil(timeout_ms / 1000.0))
    inner = [
        sys.executable, "-I", "-S", "-B", "-c", _RUNNER,
        str(cpu_seconds), str(_SANDBOX_MEMORY_BYTES),
    ]
    if _bwrap_supported():
        cmd = _bwrap_command(inner)
        isolation = "bwrap"
    else:
        cmd = inner
        isolation = "audit-hook"
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            input=code,
            capture_output=True,
            text=True,
            timeout=max(1, math.ceil(timeout_ms / 1000.0)),
            env=_SANDBOX_ENV,
        )
        timed_out = False
        stdout = proc.stdout or ""
        exit_code = proc.returncode
    except subprocess.TimeoutExpired as e:
        timed_out = True
        exit_code = -1
        raw = e.stdout or ""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        stdout = raw
    except Exception as e:
        return _fail(f"Sandbox launch failed: {e}", timeout_ms=timeout_ms)

    shown, truncated, total_lines, total_chars = truncate_lines(
        stdout, max_lines=max_lines, max_chars=max_chars
    )
    ok = (not timed_out) and exit_code == 0
    result = {
        "success": ok,
        "stdout": shown,
        "exit_code": exit_code,
        "timed_out": timed_out,
        "truncated": truncated,
        "lines": total_lines,
        "chars": total_chars,
        "timeout_ms": timeout_ms,
        "max_lines": max_lines,
        "max_chars": max_chars,
        "isolation": isolation,
        # Honest platform note: the child applies POSIX rlimits only where the
        # `resource` module exists; on Windows the parent timeout is the only
        # hard bound, so never claim memory/CPU limits there.
        "limits": ("timeout-only (no POSIX rlimits on this platform)"
                   if os.name == "nt" else "rlimits+timeout"),
    }
    if timed_out:
        result["error"] = f"Sandbox timed out after {timeout_ms}ms"
    elif exit_code == 3:
        result["error"] = "Snippet raised an exception (see stdout)"
    elif exit_code != 0:
        result["error"] = f"Sandbox exited {exit_code}"
    result["past_action_summary"] = (
        f"python_sandbox -> exit {exit_code}"
        + (" (timed out)" if timed_out else "")
        + mark_truncated(f", {total_lines} lines / {total_chars} chars", truncated, suffix=" truncated")
    )
    return result


def generate_python_sandbox_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    from apps._lib.interface import build_interface, tab_result

    if result is None:
        result = tab_result(params)

    code = params.get("code") or (result or {}).get("code") or ""
    request_lines: list[str] = []
    if code:
        code_lines = str(code).splitlines()
        request_lines.append("  Code:")
        for line in code_lines[:8]:
            capped_line, _, _ = truncate_text(line, max_chars=200, marker="...")
            request_lines.append("    " + capped_line)
        if len(code_lines) > 8:
            request_lines.append(f"    ... ({len(code_lines) - 8} more code lines)")

    max_lines = _coerce_int(
        params.get("max_lines", (result or {}).get("max_lines", _DEFAULT_MAX_LINES)),
        _DEFAULT_MAX_LINES, 1, _MAX_LINES,
    )
    max_chars = _coerce_int(
        params.get("max_chars", (result or {}).get("max_chars", _DEFAULT_MAX_OUTPUT_CHARS)),
        _DEFAULT_MAX_OUTPUT_CHARS, 1, _MAX_MAX_OUTPUT_CHARS,
    )

    def success_lines(res: dict):
        lines = [
            f"  Exit code: {res.get('exit_code')}"
            + (" (timed out)" if res.get("timed_out") else ""),
            f"  Timeout: {res.get('timeout_ms')}ms",
        ]
        shown, truncated, total_lines, total_chars = truncate_lines(
            res.get("stdout") or "", max_lines=max_lines, max_chars=max_chars
        )
        lines.append("")
        if shown.strip():
            for line in shown.splitlines():
                lines.append("  " + line)
        else:
            lines.append("  (no output)")
        if truncated:
            lines.append(f"  ... (output truncated: {total_lines} lines, {total_chars} chars)")
        return lines

    rendered = build_interface(
        "python_sandbox",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"code": "print(...)" , "confirm": true}.',
    )
    # Issue #308: final backstop so no other field can bypass the per-line caps.
    out, _, _, _ = truncate_lines(rendered, max_lines=50, max_chars=10000)
    return out


class PythonSandboxHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_python_sandbox_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        app_config = _app_config_from(params, self)
        result = execute_python(
            code=params.get("code", ""),
            timeout_ms=params.get("timeout_ms"),
            max_lines=params.get("max_lines", _DEFAULT_MAX_LINES),
            max_chars=params.get("max_chars"),
            confirm=params.get("confirm", False),
            app_config=app_config,
        )

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            # Issue #308: keep one copy of the code at the top level of the tab
            # params (it survives the update_tab_params merge) instead of
            # nesting a duplicate blob inside result.
            stored.pop("code", None)
            result["_update_tabs"] = [
                {
                    "app_id": "python_sandbox",
                    "tab_label": tab_label,
                    "params": {"result": stored, "code": str(params.get("code", "")),
                               "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "python_sandbox", f"python_sandbox exited {result.get('exit_code')}")
