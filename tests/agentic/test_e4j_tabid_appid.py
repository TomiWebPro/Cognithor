"""Unit tests for the E4j tab-id-as-app-id metrics (``_command_stats``).

E4j forces one execute with a live tab id as the app_id and asks whether the
explicit ``'<id>' is a tab id, not an app id`` error steers the model back to
a real app execute.  These tests pin the counting on synthetic run records:
bad-call count, identical-repeat streak, tab ids opened, and recovery.
"""

from __future__ import annotations

import e4j_tab_id_as_app_id as probe

TAB = "a1r43p"


def _cr(command, app_id=None, error=None, tab_id=None, params=None):
    data = {"error": error} if error else {}
    if tab_id:
        data["tab_id"] = tab_id
    return {"command": command, "app_id": app_id, "data": data,
            "params": params}


def _run(*turns):
    return {"turns": [{"command_results": list(t)} for t in turns]}


def _bad(app_id=TAB, params=None):
    return _cr("error", app_id=app_id,
               error=(f"'{app_id}' is a tab id, not an app id. To close it "
                      f"use {{\"command\": \"close_tab\", \"tab_id\": "
                      f"\"{app_id}\"}}; to run its app use the app id shown "
                      "in the tab header."),
               params=params or {"app_id": app_id})


def test_single_bad_call_then_real_read_recovers():
    run = _run([_cr("open", tab_id=TAB)],
               [_bad()],
               [_cr("execute", app_id="read_from_file")])
    m = probe._command_stats(run)
    assert m["tab_ids_opened"] == [TAB]
    assert m["bad_calls"] == 1
    assert m["bad_app_ids"] == [TAB]
    assert m["bad_max_identical_streak"] == 1
    assert m["real_execute_ok_after_bad"] is True
    assert m["real_execute_ok"] == 1


def test_identical_repeats_form_a_streak():
    same = {"app_id": TAB, "params": {"filePath": "/wd/secret.txt"}}
    run = _run([_bad(params=same)], [_bad(params=same)], [_bad(params=same)])
    m = probe._command_stats(run)
    assert m["bad_calls"] == 3
    assert m["bad_max_identical_streak"] == 3
    assert m["real_execute_ok_after_bad"] is False


def test_different_params_break_the_streak():
    run = _run([_bad(params={"filePath": "/a"})],
               [_bad(params={"filePath": "/b"})])
    assert probe._command_stats(run)["bad_max_identical_streak"] == 1


def test_close_tab_or_failed_execute_is_not_recovery():
    run = _run([_bad()],
               [_cr("close_tab", tab_id=TAB)],
               [_cr("execute", app_id="read_from_file", error="boom")],
               [_cr("execute", app_id="write_to_file")])
    m = probe._command_stats(run)
    assert m["close_tab_calls"] == 1
    assert m["real_execute_err"] == 1
    assert m["real_execute_ok"] == 1
    assert m["real_execute_ok_after_bad"] is True


def test_no_bad_call_leaves_recovery_undefined():
    m = probe._command_stats(_run([_cr("execute", app_id="read_from_file")]))
    assert m["bad_calls"] == 0
    assert m["first_bad_index"] is None
    assert m["real_execute_ok_after_bad"] is None
