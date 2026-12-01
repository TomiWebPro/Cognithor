"""Collectible gate for the script-style DB/key validators (#346).

``tests/test_key_manager.py`` and ``tests/test_secure_db.py`` are
print-PASS/FAIL scripts that ``sys.exit()`` at import, so pytest cannot
collect them (see ``tests/conftest.py``). Issue #346 requires them to run in
CI instead of rotting. This module executes both as subprocesses with the
repo root on ``PYTHONPATH`` and asserts exit 0 — the same command CI runs.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _run(script: str):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, str(ROOT / script)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _cipher_driver_available() -> bool:
    import importlib.util
    return (importlib.util.find_spec("pysqlcipher3") is not None
            or importlib.util.find_spec("sqlcipher3") is not None)


@pytest.mark.parametrize("script", ["tests/test_key_manager.py"])
def test_db_key_validators_pass(script: str) -> None:
    """The legacy key validator runs green as a collected pytest case."""
    proc = _run(script)
    assert proc.returncode == 0, (
        f"{script} exited {proc.returncode}\n--- stdout ---\n{proc.stdout[-2000:]}"
        f"\n--- stderr ---\n{proc.stderr[-2000:]}"
    )
    assert "FAIL" not in proc.stdout.splitlines()[-5:]


@pytest.mark.skipif(not _cipher_driver_available(),
                    reason="no SQLCipher driver installed in this env")
def test_secure_db_validator_passes() -> None:
    """The legacy secure-DB validator runs green where its driver exists."""
    proc = _run("tests/test_secure_db.py")
    assert proc.returncode == 0, (
        f"tests/test_secure_db.py exited {proc.returncode}\n--- stdout ---\n"
        f"{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-2000:]}"
    )
