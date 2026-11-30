"""Terminal children must not inherit the host environment (#431).

The handler used to spawn ``subprocess.Popen(..., env=None)``, so every child
inherited ``os.environ`` — including ``COGNITHOR_DB_KEY`` and provider API keys
— and both ``echo $VAR`` in shell mode and allowlisted env-printing binaries
could replay them into the agent-visible tab. Every spawn now passes
``env=_child_env()``: PATH/LANG/locale only, never a secret.

Observation smokes, no wording snapshots: structural facts (``env=_child_env()``
here, while both sibling subprocess apps scrub theirs) plus real executes where
a sentinel env var cannot reach stdout in either direct or shell mode, and the
rendered tab carries no sentinel.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from app_check import ROOT

from apps.terminal import handler as terminal_handler

SENTINEL = "SENTINEL-SECRET-431"


def test_execute_command_passes_a_scrubbed_env() -> None:
    """#431 fixed: the spawn passes a minimal env; no os.environ copy."""
    src = inspect.getsource(terminal_handler.execute_command)
    assert "subprocess.Popen(" in src
    assert "env=_child_env()" in src
    assert "os.environ" not in src
    assert re.search(r"\benv\s*=\s*os\.environ", src) is None

    env = terminal_handler._child_env()
    assert "PATH" in env
    assert "COGNITHOR_DB_KEY" not in env
    assert not any(key.startswith("COGNITHOR_") for key in env)

    sandbox_src = (ROOT / "apps" / "python_sandbox" / "handler.py").read_text(encoding="utf-8")
    git_src = (ROOT / "apps" / "git" / "handler.py").read_text(encoding="utf-8")
    assert "env=_SANDBOX_ENV" in sandbox_src
    assert "env=_GIT_ENV" in git_src


def test_host_env_var_is_not_observable_through_an_allowlisted_binary(
    tmp_path: Path, monkeypatch
) -> None:
    """A fake allowlisted binary cannot read the injected secret."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake_echo = bindir / "echo"
    fake_echo.write_text(
        "#!/bin/sh\nprintf '%s\\n' \"$COGNITHOR_AUDIT_SENTINEL\"\n",
        encoding="utf-8",
    )
    fake_echo.chmod(0o755)

    # PATH is a non-secret knob and is preserved, so this fake echo is the one
    # that runs; the secret itself is not in the child environment.
    monkeypatch.setenv("PATH", str(bindir))
    monkeypatch.setenv("COGNITHOR_AUDIT_SENTINEL", SENTINEL)

    result = terminal_handler.execute_command("echo hello")
    assert result["success"] is True, result
    assert result["exit_code"] == 0
    assert result["shell"] is False
    assert SENTINEL not in result["stdout"]
    assert result["stdout"].strip() == ""

    rendered = terminal_handler.generate_terminal_interface({
        "_last_command": "echo hello",
        "_last_stdout": result["stdout"],
        "_last_exit_code": result["exit_code"],
        "_last_stdout_chars": result["stdout_chars"],
    })
    assert SENTINEL not in rendered


def test_shell_mode_cannot_expand_the_secret(monkeypatch) -> None:
    """`echo $VAR` through /bin/sh sees the scrubbed env, not os.environ."""
    monkeypatch.setenv("COGNITHOR_AUDIT_SENTINEL", SENTINEL)
    cfg = {"mode": "safe", "allow_shell": True}

    result = terminal_handler.execute_command("echo $COGNITHOR_AUDIT_SENTINEL", app_config=cfg)
    assert result["success"] is True, result
    assert result["shell"] is True
    assert result["sandbox"] is False  # shell mode cannot claim a jail
    assert SENTINEL not in result["stdout"]
