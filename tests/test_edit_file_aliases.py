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


@pytest.mark.parametrize(
    "old_key,new_key",
    [
        ("old_string", "new_string"),
        ("oldText", "newText"),
        ("old_text", "new_text"),
    ],
)
def test_edit_file_accepts_content_aliases(tmp_path: Path, old_key: str, new_key: str) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("alpha beta\n", encoding="utf-8")

    handler = EditFileHandler()
    res = handler.execute({
        "path": str(target),
        old_key: "beta",
        new_key: "gamma",
        "_app_config": {"allowed_roots": [str(tmp_path)]},
    })
    assert res["success"] is True
    assert res["replacements"] == 1
    assert target.read_text(encoding="utf-8") == "alpha gamma\n"


def test_edit_file_accepts_empty_new_string_alias_and_replace_all(tmp_path: Path) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("foo bar foo\n", encoding="utf-8")

    handler = EditFileHandler()
    res = handler.execute({
        "path": str(target),
        "old_string": "foo",
        "new_string": "",
        "replace_all": True,
        "_app_config": {"allowed_roots": [str(tmp_path)]},
    })
    assert res["success"] is True
    assert res["replacements"] == 2
    assert target.read_text(encoding="utf-8") == " bar \n"


def test_edit_file_missing_old_new_mentions_aliases(tmp_path: Path) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("x\n", encoding="utf-8")
    handler = EditFileHandler()
    r1 = handler.execute({"path": str(target), "new_string": "y"})
    assert r1["success"] is False
    assert "old_string" in r1["error"]
    r2 = handler.execute({"path": str(target), "old_string": "x"})
    assert r2["success"] is False
    assert "new_string" in r2["error"]


def _edit(tmp_path: Path, **action) -> dict:
    return EditFileHandler().execute({
        "path": str(tmp_path / "sample.txt"),
        "_app_config": {"allowed_roots": [str(tmp_path)]},
        **action,
    })


def test_line_edit_modes_accept_the_same_aliases(tmp_path: Path) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("a\nb\nc\nd\n", encoding="utf-8")

    assert _edit(tmp_path, startLine=2, endLine=3, new_string="B")["success"]
    assert target.read_text(encoding="utf-8") == "a\nB\nd\n"
    assert _edit(tmp_path, insertAfterLine=0, newText="top")["success"]
    assert target.read_text(encoding="utf-8") == "top\na\nB\nd\n"

    res = _edit(tmp_path, edits=[
        {"old_string": "top", "new_string": "TOP"},
        {"startLine": 3, "newString": "bee"},
    ])
    assert res["success"] and res["replacements"] == 2
    assert target.read_text(encoding="utf-8") == "TOP\na\nbee\nd\n"


def test_one_bad_edit_leaves_the_file_untouched(tmp_path: Path) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("a\nb\n", encoding="utf-8")

    for bad in ({"old_string": "b"}, {"oldString": "missing", "newString": "x"}, "nope"):
        res = _edit(tmp_path, edits=[{"startLine": 1, "newString": "A"}, bad])
        assert res["success"] is False
        assert res["error"].startswith("edits[1]: ")
        assert target.read_text(encoding="utf-8") == "a\nb\n"
