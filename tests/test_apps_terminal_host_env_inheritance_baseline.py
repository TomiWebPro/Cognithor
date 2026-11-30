"""Terminal children inherit the full host environment (#431).

Issue #431 was filed against an in-flight terminal rewrite whose
``allow_shell`` / ``mode=unrestricted`` paths skip the metacharacter guard and
let ``$VAR`` reach ``/bin/sh``, so a sentinel (or ``COGNITHOR_DB_KEY`` /
``COGNITHOR_<provider>_api_key``) lands in agent-visible stdout. That rewrite is
not in this tree: the handler runs a bare-name allowlist with ``shell=False``
and the metacharacter filter intact. The underlying boundary is still crossed,
though — ``subprocess.run(...)`` has no ``env=`` argument, so every child gets
the complete parent ``os.environ``.

Observation smokes, no wording snapshots: structural facts (no ``env=`` here,
while both sibling subprocess apps scrub theirs) plus one real execute where a
sentinel env var reaches stdout through the inherited ``PATH`` and is
re-rendered into the tab interface. Pinned as a KNOWN BASELINE so an
env-scrubbing fix flips these. No app, core or issue edits.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from app_check import ROOT

from apps.terminal import handler as terminal_handler

SENTINEL = "SENTINEL-SECRET-431"


def test_execute_command_spawns_without_a_scrubbed_env_known_baseline() -> None:
    """KNOWN BASELINE (#431): no env= here; the two sibling apps do pass one."""
    src = inspect.getsource(terminal_handler.execute_command)
    assert "subprocess.run(" in src
    assert "shell=False" in src
    assert re.search(r"\benv\s*=", src) is None
    assert "env" not in inspect.signature(terminal_handler.execute_command).parameters

    sandbox_src = (ROOT / "apps" / "python_sandbox" / "handler.py").read_text(encoding="utf-8")
    git_src = (ROOT / "apps" / "git" / "handler.py").read_text(encoding="utf-8")
    assert "env=_SANDBOX_ENV" in sandbox_src
    assert "env=_GIT_ENV" in git_src


def test_inherited_env_var_reaches_stdout_and_tab_render_known_baseline(
    tmp_path: Path, monkeypatch
) -> None:
    """KNOWN BASELINE (#431): a host env var is observable to the agent."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake_echo = bindir / "echo"
    fake_echo.write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$COGNITHOR_AUDIT_SENTINEL\"\n",
        encoding="utf-8",
    )
    fake_echo.chmod(0o755)

    # subprocess.run(shell=False, env=None) uses the inherited os.environ both
    # to resolve the bare binary name and inside the child, so this fake echo
    # is the one that runs and it can read the injected secret.
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("COGNITHOR_AUDIT_SENTINEL", SENTINEL)

    result = terminal_handler.execute_command("echo hello")
    assert result["success"] is True
    assert "shell" not in result  # not the (absent) shell path from the issue
    assert result["exit_code"] == 0
    assert SENTINEL in result["stdout"]

    rendered = terminal_handler.generate_terminal_interface({
        "_last_command": "echo hello",
        "_last_stdout": result["stdout"],
        "_last_exit_code": result["exit_code"],
        "_last_stdout_chars": result["stdout_chars"],
    })
    assert SENTINEL in rendered
