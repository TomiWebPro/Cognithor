"""Metadata-only fs apps must not enumerate service paths (#483).

``list_directory``, ``file_search`` and ``file_watch`` resolve with the shared
``apps/_lib/path_guard.py`` and then apply its ``service_path_error`` deny-list,
both to the requested root and to each entry they walk. Service DB names,
sizes and mtimes therefore stay hidden, as they do on the read side. The file
keeps its original name.

Real, read-only executes of the three handlers against the service ``data/``
tree, alongside a control proving ``read_from_file`` denies that same tree and
ordinary workspace directories stay observable (agent.md rule 1: observe,
don't assert wording).
"""

from __future__ import annotations

from pathlib import Path

import apps.file_search.handler as fsearch
import apps.file_watch.handler as fwatch
import apps.list_directory.handler as listing
import apps.read_from_file.handler as readfile
from app_check import ROOT

GUARD = ROOT / "apps" / "_lib" / "path_guard.py"
LOCAL_GUARD_APPS = (
    "read_from_file",
    "sqlite_query",
    "write_to_file",
    "edit_file",
    "patch_apply",
)
METADATA_APPS = ("list_directory", "file_search", "file_watch")
CONFIG = {"fs_allow_roots": [str(ROOT)]}


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def test_shared_path_guard_now_owns_the_service_path_policy() -> None:
    """#288: the shared guard exposes the service-path deny-list."""
    src = _src(GUARD)
    assert "def get_allowed_roots(" in src
    assert "def resolve_fs_path(" in src
    # Issue #449: the shared temp dir is NEVER an implicit root — the
    # default is workspace-only, so /tmp must not appear in the guard.
    assert "tempfile.gettempdir()" not in src
    assert "def service_path_error(" in src
    for token in ("cognithor.db", ".git", "apps", "core"):
        assert token in src, token


def test_metadata_apps_use_the_shared_deny_list_not_a_local_copy() -> None:
    """#483: five apps keep an older local stand-in; these three use _lib."""
    for app_id in LOCAL_GUARD_APPS:
        src = _src(ROOT / "apps" / app_id / "handler.py")
        assert "_service_path_error(" in src, app_id
        assert "resolve_fs_path(" in src, app_id
    for app_id in METADATA_APPS:
        src = _src(ROOT / "apps" / app_id / "handler.py")
        assert "resolve_fs_path(" in src, app_id
        assert "def _service_path_error(" not in src, app_id
        assert "service_path_error(" in src, app_id


def _assert_denied(result: dict) -> None:
    assert result["success"] is False
    assert result.get("error")
    for leaked in ("entries", "matches", "snapshot"):
        assert not result.get(leaked), leaked


def test_list_directory_denies_the_service_data_tree() -> None:
    """#483: data/ cannot be listed."""
    _assert_denied(listing.execute_list_directory("data", limit=10, app_config=CONFIG))


def test_file_search_denies_the_service_data_tree() -> None:
    """#483: the live DB path and size are not searchable."""
    _assert_denied(
        fsearch.execute_file_search("*.db", path="data", max_results=5, app_config=CONFIG)
    )


def test_file_watch_denies_the_service_data_tree() -> None:
    """#483: nothing under data/ is snapshotted or persisted."""
    _assert_denied(
        fwatch.execute_file_watch("data", previous_snapshot={}, app_config=CONFIG)
    )


def test_read_from_file_denies_the_same_tree_control() -> None:
    """Control (#483): the read-side stand-in really does deny service paths."""
    for name in ("cognithor.db", "cognithor_logs.db"):
        denied = readfile.execute_read_file(
            f"data/{name}", max_chars=60, app_config=CONFIG
        )
        assert denied["success"] is False
        assert denied.get("error")


def test_ordinary_workspace_directory_is_still_observable_control() -> None:
    """Control (#483): the guard is not a blanket denial of the workspace."""
    result = listing.execute_list_directory(".", limit=200, app_config=CONFIG)
    assert result["success"] is True
    names = [entry["name"] for entry in result["entries"]]
    assert "docs" in names and "tests" in names, names
    # The walk applies the deny-list per entry too, not only to the root.
    assert not {"apps", "core", "data"} & set(names), names
