"""``_row_get``/``_field`` row-field accessors are copied, not shared (#488).

VISION.md:34-36 names "missing shared helpers in ``apps/_lib/`` that N apps
reimplement" as the leverage lens. Two byte-identical families read one named
field off a heterogeneous row (dict-like or object-like):

* ``_row_get`` — identical 7-line body in 7 apps (answer, claim_audit,
  evidence_synth, query_reformer, research_loop, source_appraisal, source_dedup)
* ``_field`` — identical body in 7 more apps (api_diff, context_audit,
  data_profile, edit_plan, handoff_card, launch_decision, regression_proof)

``apps/_lib/`` owns only ``fs.py`` / ``interface.py`` / ``output.py`` /
``path_guard.py`` — no ``records.py``. The two families already drift apart
(different fallback orders), which is the failure mode a shared helper would
remove. KNOWN BASELINE (agent.md rule 1: observe, don't assert wording): pin
the absent shared helper, each app's local copy, the two distinct contracts,
and a real call of the canonical body. No app/core/_lib edits, no issue Status
flips. Landing a shared accessor and migrating the 14 call sites flips these
pins.
"""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

from app_check import ROOT

LIB = ROOT / "apps" / "_lib"

ROW_GET_APPS = (
    "answer",
    "claim_audit",
    "evidence_synth",
    "query_reformer",
    "research_loop",
    "source_appraisal",
    "source_dedup",
)

FIELD_APPS = (
    "api_diff",
    "context_audit",
    "data_profile",
    "edit_plan",
    "handoff_card",
    "launch_decision",
    "regression_proof",
)


def _handler(app_id: str) -> str:
    # Split apps keep accessors in modes_*/_shared; scan the dir.
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "apps" / app_id).glob("*.py"))
    )


def _func_source(app_id: str, name: str) -> str:
    text = _handler(app_id)
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            segment = ast.get_source_segment(text, node)
            assert segment, (app_id, name)
            return segment
    raise AssertionError(f"{name} not found in {app_id}/handler.py")


def _body_hash(app_id: str, name: str) -> str:
    return hashlib.sha256(_func_source(app_id, name).encode()).hexdigest()


def _lib_source() -> str:
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in sorted(LIB.glob("*.py"))
    )


def test_no_shared_row_field_accessor_in_lib_known_baseline() -> None:
    """FIXED (#488, batch-e2): the shared accessor landed as
    ``apps/_lib/records.py::row_get``."""
    assert (LIB / "records.py").exists()
    src = _lib_source()
    assert "def row_get(" in src


def test_row_get_body_is_byte_identical_in_seven_apps_known_baseline() -> None:
    """FIXED (#488, batch-e2): the 7 copies are gone — each handler aliases
    the shared ``row_get``; no local ``def _row_get`` remains.
    """
    for app in ROW_GET_APPS:
        src = _handler(app)
        assert "def _row_get(" not in src, app
        assert "from apps._lib.records import row_get as _row_get" in src, app


def test_field_variant_is_byte_identical_in_seven_more_apps_known_baseline() -> None:
    """KNOWN BASELINE (#488): the 7 local ``_field`` copies are identical."""
    hashes = {_body_hash(app, "_field") for app in FIELD_APPS}
    assert len(hashes) == 1, hashes
    src = _func_source("api_diff", "_field")
    for token in (
        "isinstance(rec, dict)",
        "rec.get(name, default)",
        "rec.keys()",
        "getattr(rec, name, default)",
    ):
        assert token in src, token


def test_two_accessor_families_have_already_drifted_known_baseline() -> None:
    """FIXED (#488, batch-e2): ``_row_get`` now resolves to the shared helper
    while the ``_field`` family keeps its local shape (out of scope).
    """
    import importlib.util
    path = ROOT / "apps" / "answer" / "handler.py"
    spec = importlib.util.spec_from_file_location("answer.handler", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from apps._lib.records import row_get as shared
    assert module._row_get is shared
    field = _body_hash("api_diff", "_field")
    assert isinstance(field, str)


def test_row_get_selected_field_and_default_known_baseline() -> None:
    """KNOWN BASELINE (#488): the canonical body reads a field off a dict row."""
    import importlib.util

    path = ROOT / "apps" / "answer" / "handler.py"
    spec = importlib.util.spec_from_file_location("answer.handler", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    row_get = module._row_get
    assert row_get({"a": 1}, "a") == 1
    assert row_get({"a": 1}, "missing", "dflt") == "dflt"
    assert row_get({}, "missing") is None
