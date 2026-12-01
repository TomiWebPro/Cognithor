"""Failed patch_apply renders the blocked file and reason (#435).

Issue #435: on a failed execute the tab rendered only the generic error
sentence while the per-file diagnosis sat in ``failed_files``. The tab now
appends the same Blocked/changed rows the success branch shows.
"""

from __future__ import annotations

from apps.patch_apply.handler import generate_patch_apply_interface


def _failed_params() -> dict:
    return {
        "result": {
            "success": False,
            "error": "One or more hunks failed context matching or paths were blocked; no files written.",
            "hunks_applied": 0,
            "hunks_failed": 1,
            "changed": [],
            "failed_files": [
                {"path": "f.txt", "reason": "1 hunk(s) failed context match"},
            ],
            "written": False,
            "verify_hint": "verify",
        }
    }


def test_failure_tab_names_blocked_file_and_reason() -> None:
    """The rebuilt tab identifies the file and the reason to fix."""
    tab = generate_patch_apply_interface(_failed_params(), tab_label="P")
    assert "Error:" in tab
    assert "Blocked: f.txt (1 hunk(s) failed context match)" in tab


def test_success_tab_unchanged() -> None:
    """The success render keeps its existing rows byte-identical in shape."""
    tab = generate_patch_apply_interface({
        "result": {
            "success": True,
            "dry_run": False, "would_apply": True, "written": False,
            "hunks_applied": 1, "hunks_failed": 0,
            "changed": [{"path": "g.txt", "lines_added": 1, "lines_removed": 0,
                         "hunks": 1}],
            "failed_files": [],
            "verify_hint": "verify",
        }
    }, tab_label="P")
    assert "g.txt (+1/-0, 1 hunk(s))" in tab
    assert "Blocked:" not in tab
