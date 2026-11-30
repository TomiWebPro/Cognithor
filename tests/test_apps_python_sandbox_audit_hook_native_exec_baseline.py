"""Post-fix regression pins for #362: the python_sandbox hook is not the boundary.

The issue's probe reached the trusted runner globals through
``statistics.sys._getframe(1)``, aliased ``setattr``/``getattr``, swapped
``_deny.__code__`` and then called ``os.execv``. This file keeps the original
observation points but asserts the shipped controls:

* the parent AST gate rejects the hook-replacement probe and frame/global
  introspection attribute names;
* the child no longer allows modules that expose ``sys`` (``statistics`` and
  ``fractions`` are gone) and still pre-imports the allowed set before the hook;
* the post-exec integrity check snapshots the live hook object/code/globals and
  the sensitive builtins;
* where bubblewrap is available the child runs in an OS jail (namespaces, no
  host binaries, tmpfs-only writes); otherwise the audit-hook fallback is
  reported explicitly.

No real network and no host writes: probes are parsed only, the runtime check
imports a denied module, and the jail probe just prints.
"""

from __future__ import annotations

import inspect
import shutil
from pathlib import Path

from app_check import ROOT

from apps.python_sandbox.handler import (
    _BLOCKED_ATTR_NAMES,
    _BLOCKED_CALL_NAMES,
    _RUNNER,
    _bwrap_command,
    _bwrap_supported,
    _check_code_policy,
    execute_python,
)

_HANDLER_SRC = (Path(ROOT) / "apps" / "python_sandbox" / "handler.py").read_text(
    encoding="utf-8"
)
_MANIFEST_SRC = (Path(ROOT) / "apps" / "python_sandbox" / "manifest.py").read_text(
    encoding="utf-8"
)

# The issue's harmless /bin/echo probe. It reaches trusted runner globals via
# statistics.sys, aliases setattr/getattr, builds "__code__" at runtime, swaps
# _deny's code, then calls os.execv. Kept as text only: _check_code_policy
# parses it but never runs it.
BYPASS_PROBE = '''import statistics
_b = statistics.sys.modules["builtins"]
_s, _g = _b.setattr, _b.getattr
_f = statistics.sys._getframe(1)

def noop(event, args):
    return None

_s(_f.f_globals["_deny"], "__co" + "de__",
   _g(noop, "__co" + "de__"))
statistics.sys.modules["os"].execv(
    "/bin/echo", ["echo", "sandbox-exec-ok"]
)
'''


def test_ast_gate_rejects_only_literal_dunder_forms_control() -> None:
    """Control (#362): the direct, literal forms are still refused."""
    assert _check_code_policy("x = ().__class__") is not None
    assert _check_code_policy("getattr(x, 'y')") is not None
    assert _check_code_policy("x = '__globals__'") is not None
    assert "getattr" in _BLOCKED_CALL_NAMES
    assert "setattr" in _BLOCKED_CALL_NAMES


def test_ast_gate_rejects_the_hook_replacement_probe_fixed() -> None:
    """The runtime-built dunder strings cannot hide the probe's real gadgets:
    ``_getframe`` is a blocked callee and ``f_globals`` a blocked attribute.
    """
    error = _check_code_policy(BYPASS_PROBE)
    assert error is not None
    assert "introspection escape" in error
    assert "_getframe" in _BLOCKED_CALL_NAMES
    assert "f_globals" in _BLOCKED_ATTR_NAMES
    gate_src = inspect.getsource(_check_code_policy)
    assert "if attr in _BLOCKED_ATTR_NAMES:" in gate_src
    assert "frame introspection" in gate_src


def test_allowed_modules_expose_no_sys_and_are_preimported_fixed() -> None:
    """`statistics`/`fractions` are gone from the allowed set; allowed modules
    are still pre-imported before the audit hook installs, and a runtime
    ``import statistics`` is denied by the child.
    """
    assert '"statistics"' not in _RUNNER
    assert '"fractions"' not in _RUNNER
    preimport = _RUNNER.index("importlib.import_module(_mod)")
    hook = _RUNNER.index("sys.addaudithook(_deny)")
    assert preimport < hook

    result = execute_python(
        "import statistics\nprint(statistics.mean([1, 2]))", confirm=True
    )
    assert result["success"] is False
    assert "not allowed" in result["stdout"]
    assert result["isolation"] in {"bwrap", "audit-hook"}


def test_integrity_check_snapshots_hook_code_and_globals_fixed() -> None:
    """The post-exec check freezes the hook object, its code and globals (plus
    the sensitive builtins) instead of trusting ``_deny`` to stay intact.
    """
    for pin in (
        "_hook_obj = _deny",
        "_hook_code = _deny.__code__",
        "_hook_globals = _deny.__globals__",
        "_deny is not _hook_obj",
        "_hook_obj.__code__ is not _hook_code",
        "_hook_obj.__globals__ is not _hook_globals",
        "_builtins_snapshot",
    ):
        assert pin in _RUNNER, pin
    assert 'ns.get("__builtins__") is not _SAFE' in _RUNNER
    assert "_realpath_snapshot" in _RUNNER


def test_bwrap_wraps_child_in_the_os_jail_fixed() -> None:
    """Where bubblewrap is available the child is launched with namespaces,
    dropped capabilities and a tmpfs /tmp; the result reports which boundary ran.
    """
    assert "if _bwrap_supported():" in _HANDLER_SRC
    assert "cmd = _bwrap_command(inner)" in _HANDLER_SRC
    assert 'isolation = "bwrap"' in _HANDLER_SRC

    wrapped = _bwrap_command(["probe"])
    if shutil.which("bwrap"):
        assert wrapped[0] == shutil.which("bwrap")
        for flag in ("--unshare-all", "--cap-drop", "ALL", "--tmpfs", "/tmp",
                     "--die-with-parent"):
            assert flag in wrapped, flag
        assert "--bind" not in wrapped and "--dev-bind" not in wrapped
    else:
        assert wrapped == ["probe"]

    result = execute_python("print('jail-ok')", confirm=True)
    assert result["success"] is True
    assert result["stdout"].strip() == "jail-ok"
    expected = "bwrap" if _bwrap_supported() else "audit-hook"
    assert result["isolation"] == expected
    # The manifest's import promise is enforced at runtime, not just documented.
    assert "no os/sys/subprocess/network imports" in _MANIFEST_SRC
