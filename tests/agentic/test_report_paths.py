"""Unit tests for the agentic-eval report filenames.

Two eval runs can finish inside the same second; the report writer must never
overwrite the earlier JSON/Markdown pair.  See ``_report_paths`` in
``run_agentic_eval.py``.
"""

from __future__ import annotations

import run_agentic_eval


def test_first_pair_has_no_suffix(tmp_path):
    json_path, md_path = run_agentic_eval._report_paths(
        tmp_path, "20261216-120000", "opencode-go-subq"
    )
    assert json_path.name == "20261216-120000-opencode-go-subq.json"
    assert md_path.name == "20261216-120000-opencode-go-subq.md"


def test_same_second_second_run_gets_suffix(tmp_path):
    first_json, first_md = run_agentic_eval._report_paths(
        tmp_path, "20261216-120000", "opencode-go-subq"
    )
    first_json.write_text("{}", encoding="utf-8")
    first_md.write_text("# first\n", encoding="utf-8")

    second_json, second_md = run_agentic_eval._report_paths(
        tmp_path, "20261216-120000", "opencode-go-subq"
    )
    assert second_json.name == "20261216-120000-opencode-go-subq-1.json"
    assert second_md.name == "20261216-120000-opencode-go-subq-1.md"
    # The pair shares one suffix and nothing was overwritten.
    assert first_json.read_text(encoding="utf-8") == "{}"
    assert first_md.read_text(encoding="utf-8") == "# first\n"


def test_suffix_counts_past_every_taken_pair(tmp_path):
    for n in (0, 1, 2):
        suffix = "" if n == 0 else f"-{n}"
        (tmp_path / f"20261216-120000-m{suffix}.json").write_text("{}", encoding="utf-8")
        (tmp_path / f"20261216-120000-m{suffix}.md").write_text("x", encoding="utf-8")

    json_path, md_path = run_agentic_eval._report_paths(
        tmp_path, "20261216-120000", "m"
    )
    assert json_path.name == "20261216-120000-m-3.json"
    assert md_path.name == "20261216-120000-m-3.md"


def test_leftover_markdown_also_claims_the_name(tmp_path):
    # An earlier crash may have written only one half of the pair.
    (tmp_path / "20261216-120000-m.md").write_text("x", encoding="utf-8")

    json_path, md_path = run_agentic_eval._report_paths(
        tmp_path, "20261216-120000", "m"
    )
    assert json_path.name == "20261216-120000-m-1.json"
    assert md_path.name == "20261216-120000-m-1.md"
