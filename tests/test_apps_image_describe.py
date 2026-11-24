"""image_describe: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real image description, and confirm the result flows back
through _dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
description appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _tiny_png(path: Path) -> Path:
    from PIL import Image

    img = Image.new("RGB", (4, 4), color=(40, 120, 200))
    img.save(path, format="PNG")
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
    assert check_manifest("image_describe") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        png = _tiny_png(tmp / "tiny.png")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "image_describe")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; the description appears only after execute.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "image_describe",
                "params": {"filePath": str(png)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "image_describe"

            # real execute through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "image_describe",
                "action": {"filePath": str(png)},
            }), "execute")
            assert executed["success"] is True
            assert executed["width"] == 4
            assert executed["height"] == 4
            assert executed["size_bytes"] > 0
            assert isinstance(executed["exif"], list)
            assert isinstance(executed["thumbnail"], str)
            assert executed["chars"] == len(executed["thumbnail"])
        finally:
            stop_services(services)


def test_missing_file_path_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "image_describe")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "image_describe",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert "filePath" in executed["error"]
        finally:
            stop_services(services)
