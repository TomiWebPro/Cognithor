"""Shells/interpreters/build runners cannot claim the filesystem jail (#556).

``allowed_binaries``/``extra_binaries`` are opaque names, but shells and
general-purpose interpreters execute arbitrary programs from a single argv
token, so argument-level path inspection cannot confine them. While
``sandbox_filesystem=true`` they are refused with an observable error;
``mode=unrestricted`` stays the explicit opt-out and reports ``sandbox:false``
truthfully (#425). Development-toolchain commands (#345: pytest, make, npm,
...) belong to that unrestricted path — scoped with ``working_dir`` and the
timeout/output caps — never to a jailed allowlist.

Observation smokes: drive the real handler (no files modified) and READ the
refusal versus the honest unrestricted execution.
"""

from __future__ import annotations

from pathlib import Path

from apps.terminal import handler as terminal_handler
from apps.terminal.handler import execute_command


def _jail(tmp_path: Path, **extra) -> dict:
    jail = tmp_path / "jail"
    jail.mkdir(exist_ok=True)
    (jail / "note.txt").write_text("inside\n", encoding="utf-8")
    cfg = {"mode": "safe", "sandbox_filesystem": True, "working_dir": str(jail),
           "fs_allow_roots": [str(jail)]}
    cfg.update(extra)
    return cfg


def test_interpreters_refused_while_jail_is_on_fix() -> None:
    """#556 fixed: bash/python3 via extra_binaries are refused under the jail."""
    assert "bash" in terminal_handler._JAIL_INCOMPATIBLE_BINARIES
    assert "python3" in terminal_handler._JAIL_INCOMPATIBLE_BINARIES
    assert "sh" in terminal_handler._JAIL_INCOMPATIBLE_BINARIES

    policy = terminal_handler.build_policy(
        {"mode": "safe", "extra_binaries": "bash", "sandbox_filesystem": True}
    )
    argv, err = terminal_handler._validate_and_tokenize_command("bash -c id", policy)
    assert argv is None
    assert err is not None
    assert "cannot be confined" in err


def test_build_runners_refused_while_jail_is_on_fix(tmp_path: Path) -> None:
    """#345/#556 fixed: pytest/make/npm cannot be jailed either."""
    for binary in ("pytest", "make", "npm", "cargo"):
        assert binary in terminal_handler._JAIL_INCOMPATIBLE_BINARIES, binary
        cfg = _jail(tmp_path, extra_binaries=binary)
        result = execute_command(f"{binary} --version", app_config=cfg)
        assert result["success"] is False, (binary, result)
        assert "cannot be confined" in result["error"]
        assert result["sandbox"] is True  # jail stays on; nothing ran unconfined


def test_dev_toolchain_runs_unrestricted_with_honest_reporting_fix(
    tmp_path: Path,
) -> None:
    """#345 fixed: dev commands run in unrestricted mode reporting sandbox:false."""
    cfg = _jail(tmp_path, mode="unrestricted")
    cfg.pop("fs_allow_roots", None)
    result = execute_command("echo dev-toolchain-probe", app_config=cfg)
    assert result["success"] is True
    assert result["sandbox"] is False
    assert result["mode"] == "unrestricted"
    assert any("sandbox" in note and "disabled" in note
               for note in result["policy_notes"])
    text = terminal_handler.generate_terminal_interface(
        {
            "_last_command": "echo dev-toolchain-probe",
            "_last_mode": result["mode"],
            "_last_shell": result["shell"],
            "_last_sandbox": result["sandbox"],
        }
    )
    assert "no fs jail" in text


def test_manifest_documents_the_dev_command_path_fix() -> None:
    """#345/#556 fixed: manifests stop advertising interpreters as jailable."""
    from apps.terminal import manifest as terminal_manifest

    text = str(terminal_manifest.MANIFEST)
    assert "mode=unrestricted" in text
    assert "pytest,python3" not in text  # no longer a jail-compatible example

    from apps.workflow import manifest as workflow_manifest

    text = str(workflow_manifest.MANIFEST)
    assert "testCommand" in text or "test_stage" in text or "unrestricted" in text
