"""Batch E1: tab-authoritative state echo + post-execute tab replay caps.

Two patterns (audits/PLAN.md Phase 1):
1. When a labeled tab is present the execute result must NOT repeat the full
   state (tab-less/offline callers keep the old shape).
2. Post-execute tabs render a bounded preview, not the full rows/output;
   the complete data stays in the one-shot execute result.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


# --------------------------------------------------------------------------- #
# Pattern 1: no state echo when a labeled tab is present
# --------------------------------------------------------------------------- #

def test_recipe_book_376_no_recipe_state_echo_with_tab():
    from apps.recipe_book.handler import RecipeBookHandler
    h = RecipeBookHandler()
    labeled = h.execute({"agent_id": "a1", "_tab_label": "t", "op": "list"})
    assert labeled["success"]
    assert "recipe_state" not in labeled
    assert labeled["_update_tabs"][0]["params"]["recipe_state"] is not None
    plain = h.execute({"agent_id": "a1", "op": "list"})
    assert "recipe_state" in plain


def test_repo_map_378_no_state_json_echo_with_tab():
    from apps.repo_map.handler import RepoMapHandler
    src = json.dumps([{"path": "a.py", "text": "def f():\n    pass\n"}])
    labeled = RepoMapHandler().execute(
        {"agent_id": "a1", "_tab_label": "t", "op": "map", "sources_json": src})
    assert labeled["success"]
    assert "state_json" not in labeled
    assert labeled["_update_tabs"][0]["params"]["state_json"]
    plain = RepoMapHandler().execute({"agent_id": "a1", "op": "map", "sources_json": src})
    assert "state_json" in plain


def test_repo_map_561_tab_state_json_is_valid_object():
    from apps.repo_map.handler import RepoMapHandler
    big = "\n".join(f"def f{i}():\n    return {i}" for i in range(60))
    src = json.dumps([{"path": "big.py", "text": big}])
    labeled = RepoMapHandler().execute(
        {"agent_id": "a1", "_tab_label": "t", "op": "map", "sources_json": src})
    assert labeled["success"]
    stored = labeled["_update_tabs"][0]["params"]["state_json"]
    assert isinstance(stored, dict)  # not a hand-truncated string
    assert "modules" in stored
    json.dumps(stored)  # round-trips
    from apps.repo_map.handler import _parse_state
    assert _parse_state(stored) is not None


def test_run_control_380_no_state_json_echo_with_tab():
    from apps.run_control.handler import RunControlHandler
    labeled = RunControlHandler().execute(
        {"agent_id": "a1", "_tab_label": "t", "mode": "trace",
         "op": "start", "run_id": "r1", "goal": "g"})
    assert labeled["success"]
    assert "state_json" not in labeled
    assert labeled["_update_tabs"][0]["params"]["state_json"]
    plain = RunControlHandler().execute(
        {"agent_id": "a1", "mode": "trace", "op": "start", "run_id": "r1", "goal": "g"})
    assert "state_json" in plain


def test_answer_386_no_registry_echo_with_tab():
    from apps.answer.handler import AnswerHandler
    labeled = AnswerHandler().execute(
        {"agent_id": "a1", "_tab_label": "t", "stage": "seed", "title": "T", "question": "Q"})
    assert labeled["success"]
    for key in ("fix", "outline", "claims", "draft", "sources",
                "sections", "issues", "gaps", "goals", "uncovered"):
        assert key not in labeled, key
    assert labeled["_update_tabs"][0]["params"]["answer_state"]
    plain = AnswerHandler().execute(
        {"agent_id": "a1", "stage": "seed", "title": "T", "question": "Q"})
    assert "outline" in plain


def test_handoff_card_392_no_cards_state_echo_with_tab():
    from apps.handoff_card.handler import HandoffCardHandler
    labeled = HandoffCardHandler().execute(
        {"agent_id": "a1", "_tab_label": "t", "op": "capture",
         "name": "c1", "value": {"a": "b"}})
    assert labeled["success"]
    assert "cards_state" not in labeled
    assert labeled["_update_tabs"][0]["params"]["cards_state"] == {"c1": {"a": "b"}}
    plain = HandoffCardHandler().execute(
        {"agent_id": "a1", "op": "capture", "name": "c1", "value": {"a": "b"}})
    assert "cards_state" in plain


def test_run_compose_501_single_state_json_copy_with_tab():
    from apps.run_compose.handler import RunComposeHandler
    labeled = RunComposeHandler().execute({"agent_id": "a1", "_tab_label": "t", "mode": "plan"})
    assert labeled["success"]
    assert "state_json" not in labeled
    params = labeled["_update_tabs"][0]["params"]
    assert params["state_json"]
    assert "state_json" not in params["result"]
    plain = RunComposeHandler().execute({"agent_id": "a1", "mode": "plan"})
    assert "state_json" in plain


def test_stage_digest_576_no_tabs_echo_with_tab():
    from apps.stage_digest.handler import StageDigestHandler
    labeled = StageDigestHandler().execute({"agent_id": "a1", "_tab_label": "t", "tabs": []})
    assert labeled["success"]
    assert "tabs" not in labeled
    assert "handoff_json" not in labeled
    plain = StageDigestHandler().execute({"agent_id": "a1", "tabs": []})
    assert "tabs" in plain


def test_agent_mail_408_no_row_echo_with_tab():
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "agent_mail")
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": "agent_mail", "params": {},
            }), "open")
            assert opened["status"] == "opened"
            sent = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "agent_mail", "tab_label": "agent_mail",
                "action": {"op": "send", "to": "bob", "subject": "hi", "body": "hello"},
            }), "execute")
            assert sent["success"]
            for key in ("messages", "message", "task_params", "reply_params"):
                assert key not in sent, key
            inbox = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "agent_mail", "tab_label": "agent_mail",
                "action": {"op": "inbox"},
            }), "execute")
            assert inbox["success"]
            assert "messages" not in inbox
            plain = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "agent_mail",
                "action": {"op": "inbox"},
            }), "execute")
            assert "messages" in plain
        finally:
            stop_services(services)


def test_cron_job_569_message_preview_and_tab_update():
    from apps.cron_job.handler import _job_summary, CronJobHandler
    long_msg = "x" * 200
    summary = _job_summary({"id": "1", "name": "n", "message": long_msg,
                            "interval_seconds": 60, "next_run": "", "last_run": None,
                            "run_count": 0, "enabled": True})
    assert summary["message"].startswith("x" * 80)
    assert "200 chars" in summary["message"]
    short = _job_summary({"id": "1", "name": "n", "message": "hi",
                          "interval_seconds": 60, "next_run": "", "last_run": None,
                          "run_count": 0, "enabled": True})
    assert short["message"] == "hi"


# --------------------------------------------------------------------------- #
# Pattern 2: post-execute tabs render a bounded preview
# --------------------------------------------------------------------------- #

def test_pdf_reader_375_preview_bounded():
    from apps.pdf_reader.handler import generate_pdf_reader_interface
    text = "\n".join(f"line {i} content here" for i in range(200))
    tab = generate_pdf_reader_interface(
        {}, "t", {"success": True, "path": "f.pdf", "page_count": 1, "pages": [], "page": 1,
                  "encrypted": False, "chars": 6000, "truncated": True, "text": text})
    assert "Text preview" in tab
    assert len(tab) < 2500


def test_relevance_score_377_no_row_replay():
    from apps.relevance_score.handler import generate_relevance_score_interface
    rows = [{"id": f"r{i}", "score": 0.5, "matched_terms": ["a"],
             "reason": "r", "url": f"https://e{i}.com/x"} for i in range(27)]
    tab = generate_relevance_score_interface(
        {"results_state": {"has_executed": True, "rows": rows, "goal": "g",
                           "top_id": "r0", "top_score": 0.9, "scored_count": 27,
                           "low_count": 0, "fetch_params": "u"}}, "t")
    assert "url: https" not in tab
    assert "execute result" in tab
    assert len(tab) < 1200


def test_feed_reader_389_top3_only():
    from apps.feed_reader.handler import generate_feed_reader_interface
    items = [{"title": f"t{i}", "link": f"http://e{i}", "published": "p", "summary": "s" * 50}
             for i in range(10)]
    tab = generate_feed_reader_interface(
        {"url": "http://f", "max_items": 10},
        "t", {"success": True, "url": "http://f", "feed_title": "F",
              "item_count": 10, "items": items})
    assert "more items in execute result" in tab
    assert "t9" not in tab
    assert "t2" in tab


def test_source_compare_399_top3_contradictions():
    from apps.source_compare.handler import generate_source_compare_interface
    rows = [{"kind": "agree", "similarity": 0.9, "reason": "same",
             "a_snippet": "a", "b_snippet": "b"} for _ in range(10)]
    rows.append({"kind": "contradict", "similarity": 0.1, "reason": "diff",
                 "a_snippet": "a1", "b_snippet": "b1"})
    tab = generate_source_compare_interface(
        {"has_executed": True, "last_op": "compare", "docs_state": {},
         "last_compare": {"label_a": "A", "label_b": "B", "agree_count": 10,
                          "contradict_count": 1, "unique_a_count": 0,
                          "unique_b_count": 0, "rows": rows, "compare_hint": "h"}}, "t")
    assert "contradict" in tab
    assert "more rows in execute result" in tab


def test_terminal_400_output_capped_per_stream():
    from apps.terminal.handler import generate_terminal_interface
    out = "\n".join(f"line {i}" for i in range(120))
    tab = generate_terminal_interface(
        {"_last_command": "ls", "_last_stdout": out, "_last_stderr": "",
         "_last_exit_code": 0, "_last_stdout_chars": len(out),
         "_last_stderr_chars": 0}, "t")
    assert "more lines in execute result" in tab
    assert "line 60" not in tab
    assert "line 0" in tab and "line 119" in tab  # both ends, still 8 lines
    assert sum("line " in row and "more" not in row for row in tab.splitlines()) == 8


def test_code_grep_409_match_preview_capped():
    from apps.code_grep.handler import generate_code_grep_interface
    matches = [{"path": f"f{i}.py", "line": i, "text": "x = 1"} for i in range(260)]
    tab = generate_code_grep_interface(
        {"query": "x"}, "t",
        {"success": True, "query": "x", "match_count": 260, "files_scanned": 5,
         "matches": matches})
    assert "60 more matches hidden by tab display cap" in tab
    assert "f199.py" in tab and "f200.py" not in tab
    assert "f0.py" in tab


def test_code_outline_410_row_preview_capped():
    from apps.code_outline.handler import generate_code_outline_interface
    syms = [{"file": "a.py", "line": i, "kind": "def", "name": f"f{i}", "signature": "()"}
            for i in range(60)]
    tab = generate_code_outline_interface(
        {}, "t", {"success": True, "mode": "outline", "symbols": syms})
    assert "more rows in execute result" in tab
    assert "f59" not in tab


def test_csv_table_412_preview_8_rows():
    from apps.csv_table.handler import generate_csv_table_interface, _PREVIEW_ROWS
    assert _PREVIEW_ROWS == 8
    rows = [[f"c{i}", f"d{i}"] for i in range(100)]
    tab = generate_csv_table_interface(
        {"head": 100}, "t",
        {"success": True, "path": "f.csv", "delimiter": ",", "columns": ["a", "b"],
         "rows": rows, "returned_count": 100, "matched_count": 100, "row_count": 100})
    assert "more rows in execute result" in tab


def test_file_search_414_persist_cap():
    from apps.file_search.handler import _PERSIST_MATCH_CAP, _compact_result_for_tab_params
    assert _PERSIST_MATCH_CAP == 200
    stored = _compact_result_for_tab_params(
        {"success": True, "matches": [{"path": f"f{i}"} for i in range(230)]})
    assert len(stored["matches"]) == 200
    assert stored["matches_omitted"] == 30


def test_git_427_stdout_preview_capped():
    from apps.git.handler import generate_git_interface
    tab = generate_git_interface(
        {}, "t", {"success": True, "working_dir": "/tmp", "exit_code": 0,
                  "stdout": "\n".join(f"commit {i}" for i in range(50)), "stderr": ""})
    assert "more lines in execute result" in tab
    assert "commit 49" not in tab


def test_html_to_text_428_571_preview_and_links_capped():
    from apps.html_to_text.handler import generate_html_to_text_interface
    links = [{"text": f"l{i}", "url": f"http://e{i}"} for i in range(40)]
    tab = generate_html_to_text_interface(
        {}, "t", {"success": True, "title": "T", "char_count": 5000,
                  "link_count": 40, "links": links, "text": "word " * 1500})
    assert "more links in execute result" in tab
    assert "[40]" not in tab
    assert "[1]" in tab


def test_http_api_429_body_preview_capped():
    from apps.http_api.handler import generate_http_api_interface
    tab = generate_http_api_interface(
        {}, "t", {"success": True, "method": "GET", "url": "http://x", "status": 200,
                  "ok": True, "body_bytes_read": 4000,
                  "body": "\n".join(f"body line {i} padding" for i in range(200))})
    assert len(tab) < 2500


def test_list_directory_430_572_display_ceiling_and_compacted_params():
    from apps.list_directory.handler import (
        generate_list_directory_interface, _tab_params_for_result)
    entries = [{"type": "file", "name": f"f{i}.py", "size": 100} for i in range(260)]
    tab = generate_list_directory_interface(
        {"path": "/tmp"}, "t",
        {"success": True, "entries": entries, "entry_count": 260})
    # P1b: the display is a high ceiling (200 = the tab-params persist cap),
    # not a tight 5-row cap that hides an ordinary listing.
    assert "f200.py" not in tab
    assert "f0.py" in tab and "f199.py" in tab
    assert "and 60 more entries in this slice" in tab
    assert len(tab) < 12000
    compacted = _tab_params_for_result({"path": "/tmp"}, {
        "success": True, "entries": [{"type": "file", "name": f"f{i}", "size": 1}
                                     for i in range(300)]})
    assert len(compacted["result"]["entries"]) == 200
    assert compacted["result"]["entries_omitted"] == 100


def test_notify_434_573_outbox_top3_and_count():
    from apps.notify.handler import generate_notify_interface
    outbox = [{"id": f"m{i}", "status": "delivered", "message": "m" * 100,
               "delivered_at": "t"} for i in range(16)]
    tab = generate_notify_interface(
        {}, "t", {"success": True, "action": "list", "outbox": outbox,
                  "outbox_count": 16})
    assert "Outbox: 16" in tab
    assert "m15" not in tab
    assert "more in execute result" in tab


def test_source_rank_440_top3_only():
    from apps.source_rank.handler import generate_source_rank_interface
    ranked = [{"domain": f"d{i}.com", "score": 0.9 - i * 0.01,
               "reasons": ["r"], "url": f"https://d{i}.com"} for i in range(12)]
    tab = generate_source_rank_interface(
        {"ranked": ranked, "best": ranked[0], "duplicates": 0}, "t")
    assert "d11.com" not in tab
    assert "d0.com" in tab


def test_text_diff_443_577_marker_only():
    from apps.text_diff.handler import generate_text_diff_interface
    diff = "@@ -1,2 +1,2 @@\n" + "\n".join(f"+added line {i}" for i in range(80))
    tab = generate_text_diff_interface(
        {}, "t", {"success": True, "a_label": "a", "b_label": "b", "changed": True,
                  "lines_added": 80, "lines_removed": 0, "hunk_count": 1, "diff": diff})
    assert "full diff in execute result" in tab
    assert "added line 79" not in tab


def test_web_search_444_top3_only():
    from apps.web_search.handler import generate_web_search_interface
    results = [{"title": f"title {i} " * 10, "url": f"https://e{i}.com/" + "p" * 120,
                "snippet": f"snippet {i} " * 30} for i in range(10)]
    tab = generate_web_search_interface(
        {"query": "q"}, "t",
        {"success": True, "query": "q", "result_count": 10, "results": results})
    assert "top 3 of 10" in tab
    assert "title 9" not in tab


def test_workflow_446_no_duplicate_recipe_or_stage_list():
    from apps.workflow.handler import generate_workflow_interface
    plan = "\n".join(f"step {i}: do thing {i}" for i in range(14))
    res = {"success": True, "recipe": "search_read_edit_test", "opened_tabs": 2,
           "steps": [{"index": 0, "app_id": "answer", "tab_label": "a"},
                     {"index": 1, "app_id": "terminal", "tab_label": "b"}],
           "rejected": [], "plan": plan}
    tab = generate_workflow_interface({"recipe": "search_read_edit_test"}, "t", res)
    assert tab.count("Recipe:") == 1
    assert "0. answer" not in tab  # plan present -> compact count line, no stage loop
    assert "Stages: 2 selected, 0 rejected" in tab
    assert "do thing 0" in tab  # plan still shown


def test_cron_job_411_interface_top3_and_marker():
    from apps.cron_job.handler import generate_cron_job_interface
    jobs = [{"id": f"j{i}", "name": f"n{i}", "enabled": True, "interval_seconds": 60,
             "next_run": "2030-01-01T00:00:00+00:00", "run_count": 0} for i in range(25)]
    tab = generate_cron_job_interface(
        {}, "t", {"success": True, "action": "list", "jobs": jobs,
                  "agent_time": "now"})
    assert "more jobs" in tab
    assert "n24" not in tab
    assert "n0" in tab
