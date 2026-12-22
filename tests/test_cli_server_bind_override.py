"""``--host`` / ``--port`` per-run overrides on the console entry point.

Q24: a bare ``cognithor`` on a fresh data dir creates the DBs and then binds
the *stored* api_port - a second instance on the same box dies with
``address already in use`` and the headless entry point had no way to pick
another port (only the TUI could change the stored value). The flags win for
one run and never write the config.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from cli_service.doctor import PROJECT_ROOT
from cli_service.server import resolve_bind


def test_flags_override_the_stored_config() -> None:
    assert resolve_bind("0.0.0.0", "4464", "127.0.0.1", 4472) == ("127.0.0.1", 4472)


def test_config_is_the_default_when_no_flags_are_given() -> None:
    assert resolve_bind("0.0.0.0", "4464") == ("0.0.0.0", 4464)
    assert resolve_bind("127.0.0.1", 8080, None, None) == ("127.0.0.1", 8080)


def test_only_one_flag_can_be_given() -> None:
    assert resolve_bind("0.0.0.0", "4464", None, 4472) == ("0.0.0.0", 4472)
    assert resolve_bind("0.0.0.0", "4464", "127.0.0.1", None) == ("127.0.0.1", 4464)


def test_blank_host_flag_falls_back_to_config() -> None:
    assert resolve_bind("10.0.0.5", "4464", "  ", None) == ("10.0.0.5", 4464)


@pytest.mark.parametrize("bad", [0, -1, 65536, 99999])
def test_out_of_range_port_is_rejected(bad: int) -> None:
    with pytest.raises(ValueError):
        resolve_bind("0.0.0.0", "4464", None, bad)


def test_help_lists_the_flags() -> None:
    r = subprocess.run([sys.executable, "-m", "cli_service.server", "--help"],
                       cwd=Path(PROJECT_ROOT), capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0
    assert "--port" in r.stdout and "--host" in r.stdout


def test_invalid_port_exits_2_without_starting(tmp_path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "COGNITHOR_DATA_DIR": str(data),
        "COGNITHOR_BOOTSTRAP_FILE": str(tmp_path / "cred" / "bootstrap-admin-password"),
    }
    r = subprocess.run(
        [sys.executable, "-m", "cli_service.server", "--no-encrypt", "--port", "70000"],
        cwd=Path(PROJECT_ROOT), env=env, capture_output=True, text=True, timeout=180)
    assert r.returncode == 2
    assert "1-65535" in (r.stdout + r.stderr)
