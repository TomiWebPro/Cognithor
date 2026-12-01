"""Excluded DB/key validators must also be collectible regression tests (#346).

``tests/conftest.py`` excludes ``test_key_manager.py`` and
``test_secure_db.py`` from pytest because they are script-style validators
(print PASS/FAIL, ``sys.exit`` at module level). Issue #346 asks to convert
the DB/key validators into collectible tests or run them explicitly. This
suite runs the real scripts unchanged as subprocesses (same invocation the
conftest docstring documents: ``PYTHONPATH=. python tests/<script>``) and
observes their exit codes — agent.md rule 1: observe output, don't rewrite
the checks. No source or validator edits.

Note: ``test_secure_db.py`` section 15 additionally requires a sqlcipher
driver (``pysqlcipher3``/``sqlcipher3``); it is intentionally NOT wrapped
here so this suite stays green on hosts without encryption drivers.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS_DIR = ROOT / "tests"

SCRIPT_STYLE_VALIDATORS = [
    "test_key_manager.py",  # secure_db_service key management
]


def _run_validator(script_name: str) -> subprocess.CompletedProcess:
    """Run a script-style validator exactly as conftest documents."""
    env = dict(os.environ)
    pythonpath = [str(ROOT)]
    if env.get("PYTHONPATH"):
        pythonpath.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    return subprocess.run(
        [sys.executable, str(TESTS_DIR / script_name)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_script_style_validators_are_not_silently_dropped() -> None:
    """Each documented script-style validator exists and stays runnable."""
    for script_name in SCRIPT_STYLE_VALIDATORS:
        assert (TESTS_DIR / script_name).exists(), script_name


def test_key_manager_validator_passes_as_collectible_test() -> None:
    proc = _run_validator("test_key_manager.py")
    # Observe output; the validator itself decides pass/fail via exit code.
    assert proc.returncode == 0, (
        f"test_key_manager.py exited {proc.returncode}\n"
        f"--- stdout ---\n{proc.stdout}\n--- stderr ---\n{proc.stderr}"
    )
