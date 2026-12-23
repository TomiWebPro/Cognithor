"""The ``init`` command on the entry point (``cognithor --init``).

Q24/Q27: ``init`` was only reachable as ``python -m cli_service.onboarding
init`` while the entry point already carried ``--doctor`` / ``--version``;
this closes that gap with the same encryption resolution as the server.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from cli_service import doctor


def _run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess:
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "COGNITHOR_DATA_DIR": str(data),
        "COGNITHOR_BOOTSTRAP_FILE": str(tmp_path / "cred" / "bootstrap-admin-password"),
    }
    return subprocess.run(
        [sys.executable, "-m", "cli_service.server", *args],
        cwd=Path(doctor.PROJECT_ROOT), env=env, capture_output=True, text=True,
        timeout=180,
    )


def test_init_flag_creates_the_databases_in_the_data_dir(tmp_path: Path) -> None:
    r = _run(tmp_path, "--init", "--no-encrypt")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Initialising all services (plain-text)" in r.stdout
    assert (tmp_path / "data" / "cognithor.db").exists()
    assert (tmp_path / "data" / "cognithor_logs.db").exists()
    cred = tmp_path / "cred" / "bootstrap-admin-password"
    assert cred.exists()
    # Issue #306: only the path is printed, never the credential itself.
    password = dict(
        line.split("=", 1) for line in cred.read_text().splitlines() if "=" in line
    )["password"]
    assert password not in (r.stdout + r.stderr)


def test_init_flag_rejects_both_encryption_flags(tmp_path: Path) -> None:
    r = _run(tmp_path, "--init", "--encrypt", "--no-encrypt")
    assert r.returncode == 1
    assert "Cannot specify both --encrypt and --no-encrypt" in (r.stdout + r.stderr)


def test_init_flag_on_an_existing_plain_db_stays_plain_without_keyring_noise(
    tmp_path: Path,
) -> None:
    first = _run(tmp_path, "--init", "--no-encrypt")
    assert first.returncode == 0, first.stdout + first.stderr
    second = _run(tmp_path, "--init")
    assert second.returncode == 0, second.stdout + second.stderr
    assert "Initialising all services (plain-text)" in second.stdout
    assert "Failed to unlock" not in (second.stdout + second.stderr)
