"""Batch E2 regression tests: shared-helper adoptions + context-bloat fixes.

Covers the helpers added to ``apps/_lib/`` (issues 245/263/270/272/281/287/
312/327/465/488/491/506/527/545/546/548/549, plus 131/158-adjacent coverage)
and the observable behavior changes (phantom-file fix #491, unconditional
commit fix #287, search_pool fallback fix #546).
"""
import ast
import json

import pytest

from apps._lib import output as O
from apps._lib import interface as I
from apps._lib import params as P
from apps._lib import records as R
from apps._lib import schedule as SCH
from apps._lib import snippet as SN
from apps._lib import results as RES
from apps._lib import diff as D
from apps._lib import ast_utils as AU
from apps._lib import scan as SC
from apps._lib.state import commit_tab_state, load_tab_state, own_tab_state


# --- 327 mark_truncated --------------------------------------------------------

def test_mark_truncated_appends_once():
    assert O.mark_truncated("abc", True) == "abc (truncated)"
    assert O.mark_truncated("abc", False) == "abc"
    assert O.mark_truncated("abc (truncated)", True) == "abc (truncated)"
    assert O.mark_truncated("op -> exit 0", True, suffix=" truncated") == "op -> exit 0 truncated"


# --- 245 preview_lines ---------------------------------------------------------

def test_preview_lines_matches_legacy_shape():
    rows = [f"row {i}" for i in range(10)]
    out = O.preview_lines(rows, max_lines=50, max_chars=8000)
    assert out[0] == ""
    assert out[1] == "  row 0"
    assert len(out) == 11
    big = [f"r{i}" for i in range(100)]
    out = O.preview_lines(big, max_lines=50, max_chars=8000, marker="  ... (rows truncated)")
    assert out[-1] == "  ... (rows truncated)"
    assert len(out) == 1 + 50 + 1 + 1  # blank + rows + truncate_lines note + marker
    out = O.preview_lines(big, max_lines=50, max_chars=8000, marker=None, blank=False)
    assert out[0] == "  r0" and len(out) == 51  # 50 rows + truncate_lines note
    out = O.preview_lines(["a"], max_lines=50, max_chars=8000,
                          marker="  (capped)", force_marker=True)
    assert out[-1] == "  (capped)"


# --- 263 finalize_interface ----------------------------------------------------

def test_finalize_interface_idempotent_and_canonical():
    out = "text\nsome body without any marker"
    assert O.finalize_interface(out, True) == out + "\n  ... (interface truncated to keep the tab compact)"
    assert O.finalize_interface(out, False) == out
    once = O.finalize_interface(out, True)
    assert O.finalize_interface(once, True) == once
    # a truncate_lines note already present suppresses the extra marker
    noted = "text\n... [truncated output: 5 lines, 10 chars total]"
    assert O.finalize_interface(noted, True) == noted


# --- 546 tab_result / 545 append_request_tail ----------------------------------

def test_tab_result_fallback():
    assert I.tab_result({"result": {"a": 1}}) == {"a": 1}
    assert I.tab_result({"last_result": {"b": 2}}) == {"b": 2}
    assert I.tab_result({"result": {"a": 1}, "last_result": {"b": 2}}) == {"a": 1}
    assert I.tab_result({}) is None
    assert I.tab_result(None) is None


def test_append_request_tail_idempotent():
    lines = ["  Stage: x"]
    I.append_request_tail(lines, True)
    assert lines == ["  Stage: x", "  ... (truncated)", ""]
    I.append_request_tail(lines, True)
    assert lines.count("  ... (truncated)") == 1
    before = list(lines)
    I.append_request_tail(lines, False)
    assert lines == before


def test_search_pool_uses_shared_fallback():
    import apps.search_pool.handler as sp
    assert "tab_result(params)" in open(sp.__file__).read()


# --- 272/465 params ------------------------------------------------------------

def test_as_list_result_policy():
    assert P.as_list_result(None) == ([], "")
    assert P.as_list_result("") == ([], "")
    assert P.as_list_result([1, 2]) == ([1, 2], "")
    assert P.as_list_result("[1,2]") == ([1, 2], "")
    v, e = P.as_list_result("nope", "claims")
    assert v is None and e == "claims must be a valid JSON array"
    v, e = P.as_list_result({"a": 1})
    assert v is None and "valid JSON array" in e


def test_as_obj_result_policy():
    assert P.as_obj_result(None) == ({}, "")
    assert P.as_obj_result("") == ({}, "")
    assert P.as_obj_result({"a": 1}) == ({"a": 1}, "")
    assert P.as_obj_result('{"a": 1}') == ({"a": 1}, "")
    v, e = P.as_obj_result("[1]", "opts")
    assert v == {} and e == "opts must be a JSON object"
    v, e = P.as_obj_result("{bad}")
    assert v == {} and e == "value must be a valid JSON object"


def test_str_list_canonical():
    assert P.str_list(None) == []
    assert P.str_list(["a", " b ", "a", ""]) == ["a", "b"]
    assert P.str_list("x, y\nz") == ["x", "y", "z"]
    assert P.str_list(5) == ["5"]
    assert P.str_list(("a", "a")) == ["a"]
    assert P.str_list([" b "], clean=lambda s: None) == []


# --- 488 row_get / 549 columns_of / 312 normalize_records ---------------------

def test_row_get_orders():
    assert R.row_get({"a": 1}, "a") == 1
    assert R.row_get({"a": 1}, "missing", "dflt") == "dflt"

    class Gettable:
        def get(self, key, default=None):
            return {"a": 5}.get(key, default)
    assert R.row_get(Gettable(), "a") == 5
    assert R.row_get(Gettable(), "missing") is None
    assert R.row_get(object(), "a", "d") == "d"


def test_columns_of_order():
    assert R.columns_of([{"b": 1, "a": 2}, {"c": 3, "a": 4}]) == ["b", "a", "c"]
    assert R.columns_of([]) == []


def test_normalize_records_contract():
    rows, err, trunc = R.normalize_records('[{"a": 1}, {"a": 2}]', "items", max_rows=10)
    assert (rows, err, trunc) == ([{"a": 1}, {"a": 2}], "", False)
    rows, err, trunc = R.normalize_records("nope", "items", max_rows=10)
    assert rows is None and "valid JSON array" in err and trunc is False
    rows, err, trunc = R.normalize_records([{"a": 1}] * 5, "items", max_rows=3)
    assert rows is None and "max 3" in err
    rows, err, trunc = R.normalize_records(
        [{"id": "x", "v": "12345"}, {"id": "x", "v": "1"}],
        "items", max_rows=10, field_caps={"v": 2}, id_field="id")
    assert rows == [{"id": "x", "v": "12"}] and err == "" and trunc is True


# --- 281 iso_seconds -----------------------------------------------------------

def test_iso_seconds_wire_format():
    import datetime
    assert SCH.iso_seconds(datetime.datetime(2026, 5, 1, 12, 30, 45, 123456)) == "2026-05-01T12:30:45"
    import apps.cron_job.handler as cj
    assert cj._fmt is SCH.iso_seconds


# --- 270/287 state -------------------------------------------------------------

class _FakeCtx:
    def __init__(self, rows):
        self._rows = rows

    def list_open_tabs(self, agent_id, max_tabs=40):
        return self._rows


def _tab_row(app, label, state_key, state):
    return {"app_id": app, "tab_label": label,
            "params": json.dumps({state_key: state, "agent_id": "a1"})}


def test_own_tab_state_resolution():
    ctx = _FakeCtx([_tab_row("answer", "t1", "answer_state", {"step": 2})])
    assert own_tab_state(ctx, "a1", "answer", "t1", "answer_state") == {"step": 2}
    assert own_tab_state(ctx, "a1", "answer", "t2", "answer_state") == {}
    assert own_tab_state(ctx, "a1", "other", "t1", "answer_state") == {}
    assert own_tab_state(None, "", "answer", "t1", "answer_state") == {}
    # JSON-string state values decode (change_brief shape)
    ctx3 = _FakeCtx([{"app_id": "change_brief", "tab_label": "t1",
                      "params": json.dumps({"state_json": json.dumps({"a": 1})})}])
    assert own_tab_state(ctx3, "a1", "change_brief", "t1", "state_json",
                         json_string=True) == {"a": 1}


def test_load_tab_state_order_inline_tab_map():
    ctx = _FakeCtx([_tab_row("answer", "t1", "answer_state", {"step": 2})])
    smap = {("a1", ""): {"step": 0}}
    assert load_tab_state({"answer_state": {"step": 9}, "_tab_label": "t1"}, ctx,
                           "a1", "answer_state", smap, tab_label="t1",
                           json_string=True, app_id="answer",
                           tab_authoritative=True) == {"step": 9}
    assert load_tab_state({"_tab_label": "t1"}, ctx, "a1", "answer_state", smap,
                           tab_label="t1", json_string=True, app_id="answer",
                           tab_authoritative=True) == {"step": 2}
    assert load_tab_state({}, ctx, "a1", "answer_state", smap, tab_label=None,
                           json_string=True, app_id="answer",
                           tab_authoritative=True) == {"step": 2}
    assert load_tab_state({"_tab_label": "t9"}, ctx, "a1", "answer_state", smap,
                           tab_label="t9", json_string=True, app_id="answer",
                           tab_authoritative=True) == {}


def test_commit_tab_state_success_and_failure():
    smap = {}
    r = {"success": True, "error": ""}
    out = commit_tab_state(dict(r), {"agent_id": "a", "_tab_label": "t"},
                           app_id="app", state_key="s_state",
                           new_state={"n": 1}, state_map=smap)
    assert smap[("a", "t")] == {"n": 1}
    assert out["_update_tabs"][0]["params"]["s_state"] == {"n": 1}
    # failure preserves map, echoes working state + flags
    r2 = {"success": False, "error": "boom"}
    smap2 = {("a", "t"): {"n": 1}}
    out2 = commit_tab_state(dict(r2), {"agent_id": "a", "_tab_label": "t"},
                            app_id="app", state_key="s_state",
                            new_state={"n": 2}, state_map=smap2,
                            fallback_state={"n": 2})
    assert smap2[("a", "t")] == {"n": 1}
    echo = out2["_update_tabs"][0]["params"]["s_state"]
    assert echo["n"] == 2 and echo["last_error"] == "boom" and echo["has_executed"] is True
    # failure without fallback echoes stored state (bug-fix shape, #287)
    out3 = commit_tab_state(dict(r2), {"agent_id": "a", "_tab_label": "t"},
                            app_id="app", state_key="s_state",
                            new_state={"n": 9}, state_map=dict(smap2))
    assert out3["_update_tabs"][0]["params"]["s_state"]["n"] == 1


# --- 506 context_window ---------------------------------------------------------

def test_context_window_chars_and_lines():
    text = "abcdefghij"
    out, trunc = SN.context_window(text, 5, before=2, after=2, max_chars=100)
    assert out == "defg" and trunc is True
    out, trunc = SN.context_window(text, 5, before=50, after=50, max_chars=100)
    assert out == text and trunc is False
    lines = "\n".join(f"l{i}" for i in range(10))
    out, trunc = SN.context_window(lines, 5, mode="lines", before=1, after=1,
                                   max_chars=10000, number_lines=True)
    assert out == "5: l4\n6: l5\n7: l6" and trunc is True
    out, trunc = SN.context_window(lines, 0, mode="lines", before=1, after=1,
                                   max_chars=10000, focus_prefix=">")
    assert out.startswith(">l0\n l1") and trunc is True
    assert SN.context_window(None, 0)[0] == ""


# --- 527 failure_result ----------------------------------------------------------

def test_failure_result_bounded_and_shaped():
    r = RES.failure_result("app", "e", defaults={"op": "run"})
    assert r["success"] is False and r["op"] == "run"
    assert r["truncated"] is False
    assert r["past_action_summary"] == "app: failed"
    long_err = "x" * 5000
    r = RES.failure_result("app", long_err, defaults={})
    assert len(r["error"]) < 1500 and r["truncated"] is True
    assert "[truncated]" in r["error"]
    assert r["past_action_summary"].endswith(" (truncated)")
    r = RES.failure_result("app", "e", defaults={"a": 1}, summary="custom",
                           state={"s": 1})
    assert r["past_action_summary"] == "custom" and r["_state"] == {"s": 1}
    r = RES.failure_result("app", "e", defaults={}, omit_summary=True)
    assert "past_action_summary" not in r


# --- 491 diff iterator + phantom fix ----------------------------------------------

PHANTOM = """diff --git a/x.py b/x.py
--- a/x.py
+++ b/x.py
@@ -1,2 +1,3 @@
 context
-removed
+++ b/evil.py
+real_add()
"""

WELLFORMED = """diff --git a/x.py b/x.py
--- a/x.py
+++ b/x.py
@@ -1,3 +1,4 @@
 import os
-old_call()
+new_call()
 context
+added()
"""


def test_iter_diff_phantom_plus_is_added_text():
    pairs = list(D.iter_diff(PHANTOM))
    assert len(pairs) == 1
    fh, h = pairs[0]
    assert fh["path"] == "x.py"
    assert "++ b/evil.py" in h["added"]
    assert h["new_text"] == ["context", "++ b/evil.py", "real_add()"]


def test_code_gate_commit_message_no_phantom():
    from apps.code_gate.handler import parse_diff as cg_parse
    from apps.commit_message.handler import parse_diff as cm_parse
    assert cg_parse(PHANTOM)["paths"] == ["x.py"]
    files, _, _, _ = cm_parse(PHANTOM)
    assert [f["path"] for f in files] == ["x.py"]
    # well-formed diffs keep full aggregation
    r = cg_parse(WELLFORMED)
    assert r["paths"] == ["x.py"] and len(r["added"]) == 2
    f2, hunks, syms, _ = cm_parse(WELLFORMED)
    assert f2[0]["added"] == 2 and hunks == 1


def test_patch_apply_consumes_shared_iterator():
    from apps.patch_apply.handler import _parse_diff
    files, err, trunc = _parse_diff(PHANTOM, 1, 200, 1000)
    assert err == "" and len(files) == 1
    assert files[0]["hunks"][0]["added"] == 2
    assert files[0]["hunks"][0]["new_text"][1] == "++ b/evil.py"


# --- 478 collect_symbols ----------------------------------------------------------

SAMPLE_MOD = "import os\n__all__ = ['foo']\ndef foo(a):\n    return a\nclass Bar:\n    def m(self):\n        pass\nCONST_X = 1\ndef _priv():\n    pass\n"


def test_collect_symbols_core():
    tree = ast.parse(SAMPLE_MOD)
    syms, trunc = AU.collect_symbols(tree, sig_fn=lambda n: "sig")
    names = [s["name"] for s in syms]
    assert names == ["foo", "Bar", "Bar.m"]
    assert trunc is False
    syms, trunc = AU.collect_symbols(tree, include_private=True,
                                     include_constants=True,
                                     sig_fn=lambda n: "sig" if n is not None else None)
    kinds = {s["name"]: s["kind"] for s in syms}
    assert kinds["CONST_X"] == "constant" and kinds["_priv"] == "function"
    syms, trunc = AU.collect_symbols(tree, max_symbols=1,
                                     sig_fn=lambda n: "s")
    assert len(syms) == 1 and trunc is True
    syms, trunc = AU.collect_symbols(tree, exclude={"foo"}, budget=10,
                                     sig_fn=lambda n: "s")
    assert "foo" not in [s["name"] for s in syms]


# --- 548 scan ---------------------------------------------------------------------

def test_scan_severity_model():
    assert SC.finding(rule="r")["severity"] == "medium"
    assert SC.norm_severity("SEVERE") == ("critical", True)
    assert SC.norm_severity("nope") == ("medium", False)
    assert SC.at_floor("high", "medium") is True
    assert SC.at_floor("low", "medium") is False
    assert SC.at_floor("mystery", "medium", unknown_rank=0) is False
    assert SC.scan_summary("code_gate", "run", a=1) == "code_gate run: a=1"

    from apps.code_gate.handler import _norm_severity as cg_norm
    from apps.code_scan._shared import _norm_severity as cs_norm
    assert cg_norm("severe") == ("critical", True)
    assert cg_norm("fatal") == ("high", True)
    assert cs_norm("fatal") == ("critical", True)
    assert cs_norm("convention") == ("medium", True)


# --- done-issue spot checks ----------------------------------------------------------

def test_read_from_file_result_is_bounded():
    from apps.read_from_file.handler import execute_read_file
    import tempfile, os, shutil
    d = tempfile.mkdtemp()
    path = os.path.join(d, "big.txt")
    with open(path, "w") as fh:
        fh.write("0123456789\n" * 3000)
    try:
        # Default window is now the whole file up to the 512k hard cap.
        res = execute_read_file(path, app_config={"fs_allow_roots": [d]})
        assert res.get("success") is True
        blob = json.dumps(res)
        assert len(blob) < 600000
        assert "content" in res
        assert res.get("truncated") is False
        # An explicit smaller window still bounds the result.
        capped = execute_read_file(path, app_config={"fs_allow_roots": [d]}, max_chars=1000)
        assert capped.get("success") is True
        assert capped.get("truncated") is True
        assert len(capped["content"]) <= 1100
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_list_directory_result_is_paginated():
    from apps.list_directory.handler import execute_list_directory
    import tempfile, os
    with tempfile.TemporaryDirectory() as d:
        for i in range(10):
            open(os.path.join(d, f"f{i}.txt"), "w").write("x")
        res = execute_list_directory(d, offset=0, limit=3,
                                     app_config={"fs_allow_roots": [d]})
        assert res.get("success") is True
        assert res.get("returned_count") == 3
        assert res.get("truncated") is True
        assert res.get("entry_count") == 10
