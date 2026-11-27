"""image_describe smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (describe a tiny inline PNG) -> observe the capped text form ->
close. The image is a tiny inline PNG built into tmp_path (no external files),
so the observation is offline and deterministic.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# Tests in this sub-directory need the shared helpers on sys.path explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)

APP = "image_describe"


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
    assert check_manifest(APP) == []


def test_open_execute_observe_close(tmp_path: Path) -> None:
    from PIL import Image

    png = tmp_path / "swatch.png"
    Image.new("RGB", (8, 8), color=(128, 128, 128)).save(png, format="PNG")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, APP)

        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": APP,
            "params": {"filePath": str(png)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == APP
        assert opened["tab_id"]

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": APP,
            "action": {"filePath": str(png), "thumbnailWidth": 8},
        }), "execute")
        assert executed["success"] is True
        assert executed["format"] == "PNG"
        assert executed["width"] == 8
        assert executed["height"] == 8
        assert isinstance(executed["thumbnail"], str)

        closed = result_of(dispatch(services, agent_id, {
            "command": "close",
            "tab_id": opened["tab_id"],
        }), "close")
        assert closed["status"] == "closed"
    finally:
        stop_services(services)
