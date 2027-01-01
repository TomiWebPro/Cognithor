"""Unit tests for the E5 SWE-bench adapter's patch extraction and helpers.

No server needed: these cover the pure-git parts.

    python3 -m pytest tests/agentic/test_e5_adapter.py -q
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import e5_swebench_adapter as A  # noqa: E402


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    return repo


def test_extract_patch_includes_modified_and_new_files(tmp_path):
    repo = _repo(tmp_path)
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "notes.txt").write_text("agent wrote this\n")
    patch = A.extract_patch(repo)
    assert "diff --git a/calc.py b/calc.py" in patch
    assert "-    return a - b" in patch
    assert "+    return a + b" in patch
    assert "diff --git a/notes.txt b/notes.txt" in patch
    assert "+agent wrote this" in patch


def test_extract_patch_empty_when_nothing_changed(tmp_path):
    repo = _repo(tmp_path)
    assert A.extract_patch(repo).strip() == ""


def test_save_patch_persists_diff_before_worktree_recycle(tmp_path):
    patch = ("diff --git a/calc.py b/calc.py\n--- a/calc.py\n+++ b/calc.py\n"
             "@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n")
    path = A.save_patch(patch, "20261219-080000", "astropy__astropy-12907",
                        raw_dir=tmp_path)
    assert path is not None
    assert path.name == "20261219-080000-E5-astropy-12907-patch.diff"
    assert path.read_text() == patch
    labeled = A.save_patch(patch, "20261219-080000", "astropy__astropy-12907",
                           label="control-r1", raw_dir=tmp_path)
    assert labeled.name == "20261219-080000-E5-astropy-12907-control-r1-patch.diff"
    # An empty patch saves nothing (no junk .diff files per no-patch run).
    assert A.save_patch("  \n", "20261219-080000", "astropy__astropy-12907",
                        raw_dir=tmp_path) is None


def test_write_issue_keeps_full_statement(tmp_path):
    text = "x" * 7910
    path = tmp_path / "ISSUE.md"
    assert A.write_issue({"problem_statement": text}, path) == text
    assert path.read_text() == text


def test_csv_row_marks_patch_and_run_status():
    inst = {"instance_id": "astropy__astropy-1"}
    run = {"status": "completed", "turn_count": 7,
           "usage": {"input_tokens": 10, "output_tokens": 2, "cost": 0.0}}
    row = A._csv_row(inst, run, "diff --git a/x b/x\n", 12.34)
    assert row["task"] == "E5:astropy__astropy-1"
    assert row["pass"] == "false"
    assert row["status"] == "patch-extracted run=completed"
    assert row["turns"] == 7
    assert row["elapsed_s"] == 12.3

    empty = A._csv_row(inst, run, "", 1.0)
    assert empty["status"] == "no-patch run=completed"
