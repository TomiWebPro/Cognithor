"""code_outline: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real AST outline over a tiny inline source file, and confirm the
result flows back through _dispatch exactly as a human would drive
`python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
symbol rows appear on the execute result. Tests observe structure, not wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_SOURCE = """\
def alpha(x, y=1):
    return x + y


class Beta:
    def gamma(self):
        return 1
"""


def _tiny_source(path: Path) -> Path:
    (path / "sample.py").write_text(_SOURCE)
    return path


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest("code_outline") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = _tiny_source(Path(tmp))
        sample = str(tmp / "sample.py")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "code_outline")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; symbol rows appear only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "code_outline",
                "params": {"mode": "outline", "path": sample},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "code_outline"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_outline",
                "action": {"mode": "outline", "path": sample},
            }), "execute")
            assert executed["success"] is True
            assert executed["mode"] == "outline"
            assert executed["path"] == sample
            names = {row["name"] for row in executed["symbols"]}
            assert {"alpha", "Beta", "Beta.gamma"} <= names
        finally:
            stop_services(services)


def test_unknown_mode_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "code_outline")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "code_outline",
                "action": {"mode": "bogus"},
            }), "execute")
            assert executed["success"] is False
            assert "mode" in executed["error"]
        finally:
            stop_services(services)
