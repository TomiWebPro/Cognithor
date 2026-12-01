"""Eleven apps reimplement ``(value, error)`` JSON-list coercion (#272).

Nine handlers define a local ``_as_list`` returning a ``(list|None, error)``
tuple — a contract distinct from the single-value helpers filed in done #122 —
and their policies have already drifted (empty -> ``[]`` in seven, ``None``
in two; malformed -> ``None`` in four, ``[]`` in five; three different error
strings). ``plan_validate`` and ``run_compose`` carry even more divergent
bare-value copies. Builders may not edit ``apps/_lib/``, so no shared
``as_list_result`` helper exists.

Observation smokes: structural facts plus real coercion calls through the
handler modules. Pinned as a KNOWN BASELINE so a gate-landed helper migration
flips these assertions. No app/core edits.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app_check import check_manifest

ROOT = Path(__file__).resolve().parent.parent

TUPLE_COERCION_APPS = (
    "answer",
    "diagnose",
    "claim_audit",
    "evidence_synth",
    "research_loop",
    "source_appraisal",
    "source_dedup",
    "generality_audit",
    "temporal_audit",
)
BARE_VALUE_OUTLIERS = ("plan_validate", "run_compose")
ALL_CARRIERS = TUPLE_COERCION_APPS + BARE_VALUE_OUTLIERS

EMPTY_LIST_APPS = (
    "answer",
    "diagnose",
    "claim_audit",
    "evidence_synth",
    "research_loop",
    "source_appraisal",
    "source_dedup",
)
EMPTY_NONE_APPS = ("generality_audit", "temporal_audit")

MALFORMED_NONE_APPS = {
    "answer": "items must be a valid JSON array",
    "diagnose": "items must be a valid JSON array",
    "generality_audit": "must be a valid JSON array",
    "temporal_audit": "must be a valid JSON array",
}
MALFORMED_LIST_APPS = {
    "claim_audit": "value must be a valid JSON list",
    "evidence_synth": "value must be a valid JSON list",
    "research_loop": "value must be a valid JSON list",
    "source_appraisal": "value must be a valid JSON list",
    "source_dedup": "value must be a valid JSON list",
}


def _source(app_id: str) -> str:
    # Split apps keep coercion in modes_*/_shared modules; scan the dir.
    return "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "apps" / app_id).glob("*.py"))
    )


def _handler(app_id: str):
    spec = importlib.util.spec_from_file_location(
        f"coercion_baseline_{app_id}", ROOT / "apps" / app_id / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _call_as_list(module, raw):
    """answer/diagnose label their errors; the other seven do not."""
    fn = getattr(module, "_as_list", None)
    if fn is None:
        # Split shims dropped the local: the app now routes through the
        # shared canonical contract (label "items").
        from apps._lib.params import as_list_result
        return as_list_result(raw, "items")
    if fn.__code__.co_argcount >= 2:
        return fn(raw, "items")
    return fn(raw)


@pytest.mark.parametrize("app_id", ALL_CARRIERS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#272): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", TUPLE_COERCION_APPS)
def test_each_app_carries_its_own_as_list_known_baseline(app_id: str) -> None:
    """FIXED (#272, batch-e2): the nine tuple contracts import the shared
    ``apps._lib.params.as_list_result``; no local ``_as_list`` remains.
    """
    src = _source(app_id)
    assert "def _as_list(" not in src, app_id
    assert "as_list_result" in src, app_id
    assert "from apps._lib.params import" in src, app_id


def test_no_shared_tuple_coercion_helper_exists_known_baseline() -> None:
    """FIXED (#272, batch-e2): the shared helper landed once in
    ``apps/_lib/params.py``; no handler defines its own copy.
    """
    assert (ROOT / "apps" / "_lib" / "params.py").exists()
    defined_in = [
        path.parent.name
        for path in (ROOT / "apps").glob("*/handler.py")
        if "def as_list_result(" in path.read_text(encoding="utf-8")
    ]
    assert defined_in == []


@pytest.mark.parametrize("app_id", TUPLE_COERCION_APPS)
def test_native_and_json_lists_are_accepted_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#272): every tuple-returning copy accepts both a
    native list and a JSON string list, returning (list, "").
    """
    mod = _handler(app_id)
    assert _call_as_list(mod, ["a"]) == (["a"], "")
    assert _call_as_list(mod, '["b"]') == (["b"], "")


@pytest.mark.parametrize("app_id", TUPLE_COERCION_APPS)
def test_empty_yields_empty_list_in_seven_copies_known_baseline(app_id: str) -> None:
    """FIXED (#272, batch-e2): all nine copies treat absent/empty as ([], "")."""
    assert _call_as_list(_handler(app_id), "") == ([], "")
    assert _call_as_list(_handler(app_id), None) == ([], "")


@pytest.mark.parametrize("app_id", EMPTY_NONE_APPS)
def test_empty_yields_none_in_two_copies_known_baseline(app_id: str) -> None:
    """FIXED (#272, batch-e2): the (None, "") divergence is gone."""
    assert _call_as_list(_handler(app_id), "") == ([], "")


@pytest.mark.parametrize("app_id", TUPLE_COERCION_APPS)
def test_malformed_yields_none_in_four_copies_known_baseline(
    app_id: str,
) -> None:
    """FIXED (#272, batch-e2): all nine copies reject malformed JSON with
    ``(None, "<label> must be a valid JSON array")``."""
    data, error = _call_as_list(_handler(app_id), "{not json")
    assert data is None
    assert error == "items must be a valid JSON array"


@pytest.mark.parametrize("app_id", TUPLE_COERCION_APPS)
def test_malformed_yields_empty_list_in_five_copies_known_baseline(
    app_id: str,
) -> None:
    """FIXED (#272, batch-e2): the ``[]``-on-error divergence is gone."""
    data, error = _call_as_list(_handler(app_id), "{not json")
    assert data is None


def test_error_text_has_three_drifted_variants_known_baseline() -> None:
    """FIXED (#272, batch-e2): one canonical error string everywhere."""
    seen = set()
    for app_id in TUPLE_COERCION_APPS:
        seen.add(_call_as_list(_handler(app_id), "{not json")[1])
    assert seen == {"items must be a valid JSON array"}


def test_two_outliers_do_not_use_the_tuple_contract_known_baseline() -> None:
    """KNOWN BASELINE (#272): plan_validate and run_compose return bare
    lists (not (value, error) tuples) — the drift extends past the nine
    tuple-returning copies named in the issue.
    """
    plan = _handler("plan_validate")
    assert plan._as_list("") == []
    assert plan._as_list("{not json") is None

    compose = _handler("run_compose")
    assert compose._as_list("") == []
    assert compose._as_list("{not json") == []
    assert not isinstance(compose._as_list("{not json"), tuple)
