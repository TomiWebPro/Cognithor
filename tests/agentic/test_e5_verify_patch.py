"""Unit tests for the E5 local patch-verification tooling.

Covers the pure helpers only (no server, no worktree, no model):
patch loading from a diff or a run JSON, the F2P/P2P test selection, and the
no-truncation guarantee of the captured pytest output.

    python3 -m pytest tests/agentic/test_e5_verify_patch.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import e5_verify_patch as V  # noqa: E402

INST = {
    "instance_id": "astropy__astropy-12907",
    "FAIL_TO_PASS": ["t::f1", "t::f2"],
    "PASS_TO_PASS": ["t::p1", "t::f2", "t::p2"],
}


def test_load_patch_from_diff_file(tmp_path):
    diff = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"
    f = tmp_path / "20261219-E5-x-patch.diff"
    f.write_text(diff)
    patch, source = V.load_patch(f)
    assert patch == diff
    assert source == {"kind": "diff"}


def test_load_patch_from_run_json(tmp_path):
    rec = {"model": "opencode-go/subq-savant-1.4-free", "arm": "opencode-cli",
           "instance_id": "astropy__astropy-12907", "status": "completed",
           "patch": "diff --git a/y b/y\n"}
    f = tmp_path / "run.json"
    f.write_text(json.dumps(rec))
    patch, source = V.load_patch(f)
    assert patch == rec["patch"]
    assert source["kind"] == "run-json"
    assert source["model"] == rec["model"] and source["arm"] == rec["arm"]


def test_load_patch_empty_when_run_has_none(tmp_path):
    f = tmp_path / "run.json"
    f.write_text(json.dumps({"status": "completed"}))
    patch, source = V.load_patch(f)
    assert patch == ""
    assert source["kind"] == "run-json"


def test_tests_for_union_keeps_order_and_dedups():
    assert V.tests_for(INST, "all") == ["t::f1", "t::f2", "t::p1", "t::p2"]
    assert V.tests_for(INST, "f2p") == ["t::f1", "t::f2"]
    assert V.tests_for({}, "all") == []


def test_run_command_keeps_full_output_untouched(tmp_path):
    n_out, n_err = 300_000, 60_000
    cmd = [sys.executable, "-c",
           "import sys; sys.stdout.write('o' * %d); sys.stderr.write('e' * %d)"
           % (n_out, n_err)]
    res = V.run_command(cmd, tmp_path)
    assert res["rc"] == 0
    assert len(res["stdout"]) == n_out          # no tail truncation
    assert len(res["stderr"]) == n_err
    assert res["elapsed_s"] >= 0


def test_run_command_records_failure_rc(tmp_path):
    res = V.run_command([sys.executable, "-c", "import sys; sys.exit(3)"], tmp_path)
    assert res["rc"] == 3


def test_run_command_timeout_keeps_partial_output(tmp_path):
    res = V.run_command([sys.executable, "-c",
                         "import sys, time; sys.stdout.write('partial'); "
                         "sys.stdout.flush(); time.sleep(30)"],
                        tmp_path, timeout=1)
    assert res["rc"] == "timeout"
    assert res["stdout"] == "partial"


def test_summary_line_is_last_non_empty_stdout_line():
    run = {"stdout": "..F\n2 failed, 13 passed in 0.31s\n\n"}
    assert V._summary_line(run) == "2 failed, 13 passed in 0.31s"
    assert V._summary_line({"stdout": ""}) == ""


def test_render_log_keeps_full_output():
    out = {
        "instance_id": "astropy__astropy-12907",
        "timestamp": "20261219-000000",
        "patch_file": "p.json",
        "patch_sha1": "abc",
        "patch_chars": 10,
        "env": {"python": "3.10.22", "pytest": "9.2.0"},
        "tests": ["t::f1"],
        "runs": {
            "patched": {"cmd": ["py", "-m", "pytest"], "rc": 0,
                        "elapsed_s": 1.0, "stdout": "x" * 5000, "stderr": ""},
            "model_patch_apply": {"rc": 1, "stdout": "", "stderr": "nope"},
        },
    }
    log = V._render_log(out)
    assert "x" * 5000 in log          # full stdout, not a tail
    assert "## model_patch_apply" in log and "nope" in log
