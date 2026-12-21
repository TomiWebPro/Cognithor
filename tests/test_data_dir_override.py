"""COGNITHOR_DATA_DIR: every DB path follows the same data-directory rule.

The server, the operator console, the simulator, the encryption tools and the
API/log/endpoint stores all derive their database location from
``core.paths.data_dir``.  A module that still hardcodes the package-relative
``data/`` would silently open a different database than the rest, so each one
is probed in a fresh interpreter (the paths are bound at import time).
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (module, attribute, path is a file inside the data dir?)
PROBES = [
    ("api_service.database", "DB_DIR", False),
    ("endpoint.database", "DB_DIR", False),
    ("log_service.database", "DB_DIR", False),
    ("sim_agent_service.simulator", "DATA_DIR", False),
    ("cli_service.onboarding", "DATA_DIR", False),
    ("cli_service.interactive", "DATA_DIR", False),
    ("cli_service.server", "DB_PATH", True),
]


def _probe(module: str, attr: str, env_value: str | None) -> str:
    env = dict(os.environ)
    if env_value is None:
        env.pop("COGNITHOR_DATA_DIR", None)
    else:
        env["COGNITHOR_DATA_DIR"] = env_value
    out = subprocess.run(
        [sys.executable, "-c", f"import {module} as m; print(m.{attr})"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120,
    )
    assert out.returncode == 0, f"{module}: {out.stderr}"
    return out.stdout.strip()


def _expected(base: Path, is_file: bool) -> str:
    return str(base / "cognithor.db") if is_file else str(base)


def test_default_data_dir_is_the_checkout_data_dir():
    for module, attr, is_file in PROBES:
        assert _probe(module, attr, None) == _expected(ROOT / "data", is_file), module


def test_data_dir_env_override_wins(tmp_path):
    target = tmp_path / "custom-data"
    for module, attr, is_file in PROBES:
        assert _probe(module, attr, str(target)) == _expected(
            target.resolve(), is_file), module
