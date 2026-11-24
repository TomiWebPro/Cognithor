"""image_describe: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, describe a real image, and confirm results flow back through _dispatch
exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("image_describe") == []


def test_open_and_execute() -> None:
    from PIL import Image

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        img = tmp / "solid.png"
        Image.new("RGB", (8, 8), (40, 120, 200)).save(img, format="PNG")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "image_describe")

            # open a tab (protocol loop step). Open only reports opened/app_id;
            # description/thumbnail appear on the execute result, not here.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "image_describe",
                "params": {"filePath": str(img)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "image_describe"

            # real describe through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "image_describe",
                "action": {"filePath": str(img)},
            }), "execute")
            assert executed["success"] is True
            assert executed["format"] == "PNG"
            assert executed["width"] == 8
            assert executed["height"] == 8
            assert executed["size_bytes"] > 0
            assert executed["thumbnail"]
        finally:
            stop_services(services)


def test_missing_filepath_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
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
