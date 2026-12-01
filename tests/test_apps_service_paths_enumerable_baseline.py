"""Metadata-only fs apps enumerate service paths; the #182 deny-list is local (#483).

The shared ``apps/_lib/path_guard.py`` only checks containment under the allowed
roots — which include the repo CWD and temp — and has no service-path policy.
Five apps carry a hand-copied ``_service_path_error`` stand-in, but
``list_directory``, ``file_search`` and ``file_watch`` resolve with the shared
guard and then read/scandir/walk/snapshot the resolved root. Their success
results (and persisted tabs) carry service DB names, absolute paths, sizes and
mtimes that the read-side deny-list claims are inaccessible.

KNOWN BASELINE (agent.md rule 1: observe, don't assert wording): pin the missing
shared policy, the five local copies vs the three omissions, and real, read-only
executes of the three handlers against the service ``data/`` tree — alongside a
control proving ``read_from_file`` denies that same tree and an ordinary
workspace directory stays observable. A gate-owned helper applied at the shared
choke point flips these pins. No apps/_lib edits, no issue status flips.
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


def test_deny_list_is_five_local_copies_not_a_shared_helper_known_baseline() -> None:
    """KNOWN BASELINE (#483): the stand-in exists in five apps, not in _lib."""
    for app_id in LOCAL_GUARD_APPS:
        src = _src(ROOT / "apps" / app_id / "handler.py")
        assert "_service_path_error(" in src, app_id
        assert "resolve_fs_path(" in src, app_id
    for app_id in METADATA_APPS:
        src = _src(ROOT / "apps" / app_id / "handler.py")
        assert "resolve_fs_path(" in src, app_id
        assert "_service_path_error(" not in src, app_id
        assert "deny_service_path" not in src, app_id


def test_list_directory_enumerates_the_service_data_tree_known_baseline() -> None:
    """KNOWN BASELINE (#483): a scandir of data/ succeeds with service files."""
    result = listing.execute_list_directory("data", limit=10, app_config=CONFIG)
    assert result["success"] is True
    assert Path(result["path"]) == ROOT / "data"
    names = [entry["name"] for entry in result["entries"]]
    assert any(name.endswith(".db") for name in names), names
    assert any(entry["size"] > 0 for entry in result["entries"]), result["entries"]


def test_file_search_returns_absolute_service_db_paths_known_baseline() -> None:
    """KNOWN BASELINE (#483): walk results expose the live DB path and size."""
    result = fsearch.execute_file_search(
        "*.db", path="data", max_results=5, app_config=CONFIG
    )
    assert result["success"] is True
    matches = result["matches"]
    assert matches, matches
    for match in matches:
        assert match["name"].endswith(".db"), match
        assert Path(match["path"]).is_absolute(), match
        assert str(ROOT / "data") in match["path"], match
        assert match["size"] > 0, match


def test_file_watch_snapshots_the_service_data_tree_known_baseline() -> None:
    """KNOWN BASELINE (#483): the snapshot persists service names, size, mtime."""
    result = fwatch.execute_file_watch(
        "data", previous_snapshot={}, app_config=CONFIG
    )
    assert result["success"] is True
    assert Path(result["path"]) == ROOT / "data"
    snapshot = result["snapshot"]
    assert any(name.endswith(".db") for name in snapshot), snapshot
    for info in snapshot.values():
        assert "size" in info and "mtime" in info, info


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
    assert "apps" in names and "data" in names, names
