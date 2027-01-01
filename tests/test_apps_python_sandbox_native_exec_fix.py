"""Regression pins for #362: the python_sandbox hook is no longer the boundary.

The issue's probe reached the trusted runner globals through
``statistics.sys._getframe(1)``, aliased ``setattr``/``getattr``, swapped
``_deny.__code__`` and then called ``os.execv``. Four independent controls are
pinned here:

* the parent AST gate now rejects the frame/global introspection names the
  probe needs (`_getframe`, `gi_frame`, `f_globals`, ...);
* the child no longer allows modules that expose ``sys`` (`statistics`,
  ``fractions`` are gone);
* the post-exec integrity check snapshots the live hook object/code/globals;
* where bubblewrap is available the child runs in an OS jail with no host
  files, no host binaries and no network, so even a hook bypass cannot reach
  the service identity.

No real network and no host writes: the bwrap probe only inspects its own
private root and writes inside the tmpfs.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from apps.python_sandbox.handler import (
    _BLOCKED_ATTR_NAMES,
    _RUNNER,
    _bwrap_command,
    _bwrap_supported,
    _check_code_policy,
    execute_python,
)

ISSUE_PROBE = '''import statistics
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

FRAME_PROBE = '''g = (i for i in [])
frame = g.gi_frame
print(frame.f_globals)
'''


def test_issue_probe_is_rejected_by_the_ast_gate() -> None:
    error = _check_code_policy(ISSUE_PROBE)
    assert error and "introspection escape" in error


def test_frame_introspection_attributes_are_rejected() -> None:
    error = _check_code_policy(FRAME_PROBE)
    assert error and "frame introspection" in error


def test_allowed_modules_do_not_expose_sys() -> None:
    assert '"statistics"' not in _RUNNER
    assert '"fractions"' not in _RUNNER
    assert "gi_frame" in _BLOCKED_ATTR_NAMES and "f_globals" in _BLOCKED_ATTR_NAMES
    assert "_hook_code" in _RUNNER and "_hook_globals" in _RUNNER


def test_issue_probe_never_executes_through_the_handler() -> None:
    result = execute_python(ISSUE_PROBE, confirm=True)
    assert result["success"] is False
    assert "sandbox-exec-ok" not in result["stdout"]
    assert result["exit_code"] != 0


def test_statistics_import_is_denied_at_runtime() -> None:
    result = execute_python("import statistics\nprint(statistics.mean([1, 2]))", confirm=True)
    assert result["success"] is False
    assert "not allowed" in result["stdout"]
    assert result["isolation"] in {"bwrap", "audit-hook"}


def test_ordinary_calculator_and_json_snippets_still_work() -> None:
    calc = execute_python("print(sum(range(5)))", confirm=True)
    assert calc["success"] is True and calc["stdout"].strip() == "10"

    payload = execute_python("import json\nprint(json.dumps({'a': 1}))", confirm=True)
    assert payload["success"] is True and payload["stdout"].strip() == '{"a": 1}'


@pytest.mark.skipif(not _bwrap_supported(), reason="bubblewrap jail unavailable")
def test_bwrap_jail_hides_host_files_network_binaries_and_writes() -> None:
    probe = (
        "import os, sys\n"
        "def denied(fn):\n"
        "    try:\n"
        "        fn()\n"
        "    except Exception:\n"
        "        return True\n"
        "    return False\n"
        "checks = {\n"
        "  'host_file': denied(lambda: open('/etc/passwd').read()),\n"
        "  'repo_tree': denied(lambda: open('/home/tomi/Cognithor-p0/exec/README.md').read()),\n"
        "  'host_binary': denied(lambda: os.execv('/bin/echo', ['echo', 'x'])),\n"
        # A read-only bound host directory. The jail's own root is a private
        # tmpfs, so a write elsewhere (e.g. /opt on a CI runner whose Python
        # lives there) can succeed without reaching the host.
        "  'host_write': denied(lambda: open(sys.base_prefix + '/lib/p0-288-probe', 'w').write('x')),\n"
        "  'tmp_write': not denied(lambda: open('/tmp/p0-362-probe', 'w').write('x')),\n"
        "}\n"
        "print(checks)\n"
        "sys.exit(0 if all(checks.values()) else 4)\n"
    )
    proc = subprocess.run(
        _bwrap_command([sys.executable, "-I", "-S", "-B", "-c", probe]),
        capture_output=True, text=True, timeout=20,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    assert "'host_file': True" in proc.stdout
    assert "'host_binary': True" in proc.stdout
    assert "'host_write': True" in proc.stdout
    assert "'tmp_write': True" in proc.stdout
    assert not Path(sys.base_prefix, "lib", "p0-288-probe").exists()
