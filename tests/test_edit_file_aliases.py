"""Q38/Q40 regression tests for edit_file path parameter aliases."""
from pathlib import Path

import pytest

from apps.edit_file.handler import EditFileHandler, generate_edit_file_interface


@pytest.mark.parametrize("key", ["filePath", "path", "file_path", "filename", "file"])
def test_edit_file_accepts_path_aliases(tmp_path: Path, key: str) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("hello world\n", encoding="utf-8")

    handler = EditFileHandler()
    res = handler.execute({
        key: str(target),
        "oldString": "world",
        "newString": "cognithor",
        "_app_config": {"allowed_roots": [str(tmp_path)]},
        "_tab_label": "edit_file",
    })
    assert res["success"] is True
    assert res["replacements"] == 1
    assert target.read_text(encoding="utf-8") == "hello cognithor\n"
    tab = res["_update_tabs"][0]["params"]
    assert tab["filePath"] == str(target)


def test_edit_file_missing_path_mentions_aliases() -> None:
    handler = EditFileHandler()
    res = handler.execute({"oldString": "a", "newString": "b"})
    assert res["success"] is False
    assert "filePath is required" in res["error"]
    assert "path" in res["error"]
    assert "file_path" in res["error"]


def test_edit_file_interface_documents_aliases() -> None:
    txt = generate_edit_file_interface({})
    assert '"filePath"' in txt
    assert '"path"' in txt
    assert '"file_path"' in txt
