"""image_describe: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real image description, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`. The image is a
tiny inline PNG built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def test_manifest_valid() -> None:
    assert check_manifest("image_describe") == []


def test_open_execute_describes_image(tmp_path: Path) -> None:
    from PIL import Image

    png = tmp_path / "swatch.png"
    Image.new("RGB", (8, 8), color=(128, 128, 128)).save(png, format="PNG")

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "image_describe")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; the description appears on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "image_describe",
            "params": {"filePath": str(png)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "image_describe"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # execute results (dimensions/thumbnail) leak here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "image_describe",
            "action": {"filePath": str(png), "thumbnailWidth": 8},
        }), "execute")
        assert executed["success"] is True
        assert executed["format"] == "PNG"
        assert executed["width"] == 8
        assert executed["height"] == 8
        assert isinstance(executed["thumbnail"], str)
    finally:
        stop_services(services)


def test_missing_filepath_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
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
