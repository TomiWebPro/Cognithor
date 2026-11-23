"""image_describe: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, describe a tiny inline PNG, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`. The image is
generated in the test — no external fixture files.
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("image_describe") == []


def test_open_execute_and_describes_image(tmp_path: Path) -> None:
    from PIL import Image

    png = tmp_path / "tiny.png"
    Image.new("RGB", (8, 6), (128, 64, 32)).save(png, format="PNG")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "image_describe")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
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
            "action": {"filePath": str(png), "thumbnailWidth": 8},
        }), "execute")
        assert executed["success"] is True
        assert executed["format"] == "PNG"
        assert executed["width"] == 8
        assert executed["height"] == 6
        assert executed["mode"] == "RGB"
        assert executed["size_bytes"] > 0
        assert isinstance(executed["exif"], list)
        assert "thumbnail" in executed
        assert executed["thumbnail_width"] == 8
    finally:
        stop_services(services)


def test_missing_file_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "image_describe")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "image_describe",
            "action": {"filePath": str(tmp_path / "does-not-exist.png")},
        }), "execute")
        assert executed["success"] is False
        assert "error" in executed
    finally:
        stop_services(services)
