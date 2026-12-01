"""The bounded "normalize JSON records" composition is reimplemented with five divergent return contracts (#312).

Thirteen structured-input apps hand-roll decode -> list check -> row cap ->
per-item dict guard -> field cap -> dedupe, but the part that reaches the
agent — the return tuple — has drifted: error-first ``(rows, error,
truncated)``, truncation-first ``(rows, truncated, error)``, failure-by-
exception ``(rows, truncated)`` and a bare row list with no flag at all. The
primitive pieces are filed elsewhere (#122/#272/#121/#142); the composition
layer is unowned because builders may not edit ``apps/_lib/``.

Observation smokes: structural facts only (tuple arity, which slot carries
the error/truncation marker, whether malformed input raises), driven by real
calls into each handler module — plus a local-duplication source check. No
rendered wording, ids or timestamps. Pinned as a KNOWN BASELINE so a
gate-landed ``apps/_lib/records.py`` migration flips these into one contract.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app_check import ROOT, check_manifest

# (app_id, local helper name, extra positional args after `raw`)
CARRIERS = {
    "answer": ("_normalize_claims", (2, 50)),
    "temporal_audit": ("_normalize_claims", (2, 50)),
    "generality_audit": ("_normalize_claims", (2, 50)),
    "claim_audit": ("_decode_challenge_claims", (2, 50)),
    "query_reformer": ("_decode_deadends", (2, 50)),
    "flaky_detector": ("_decode_runs", (2,)),
    "evidence_synth": ("_normalize_sources", (False, {})),
}

ERROR_FIRST = ("answer", "temporal_audit", "generality_audit")
TRUNCATION_FIRST = ("claim_audit", "query_reformer")
MALFORMED = "{not json"


def _handler(app_id: str):
    spec = importlib.util.spec_from_file_location(
        f"normalize_baseline_{app_id}", ROOT / "apps" / app_id / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _call(app_id: str, raw):
    fn_name, extra = CARRIERS[app_id]
    return getattr(_handler(app_id), fn_name)(raw, *extra)


def _over_cap_items(app_id: str) -> list[dict]:
    """A valid over-cap batch, shaped to what each app requires per item."""
    if app_id == "temporal_audit":
        return [{"text": str(i), "sources": ["S1"], "as_of": "2024-01-01"}
                for i in range(5)]
    if app_id == "query_reformer":
        return [{"query": str(i)} for i in range(5)]
    return [{"text": str(i)} for i in range(5)]


@pytest.mark.parametrize("app_id", sorted(CARRIERS))
def test_manifest_valid(app_id: str) -> None:
    """Control (#312): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", sorted(CARRIERS))
def test_each_carrier_owns_a_local_composition_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#312): the composition is local; no shared helper exists."""
    # Split apps keep the local in modes_*/_shared; scan the dir.
    src = "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted((ROOT / "apps" / app_id).glob("*.py"))
    )
    assert f"def {CARRIERS[app_id][0]}(" in src, app_id
    assert "normalize_records" not in src, app_id


def test_no_shared_records_helper_landed_known_baseline() -> None:
    """FIXED (#312, batch-e2): the shared composition landed as
    ``apps/_lib/records.py::normalize_records``. Per-app validators keep
    their bespoke item rules (documented deferral — migration would change
    observable error contracts), so carriers still own local compositions.
    """
    assert (ROOT / "apps" / "_lib" / "records.py").exists()
    lib_src = (ROOT / "apps" / "_lib" / "records.py").read_text(encoding="utf-8")
    assert "def normalize_records(" in lib_src
    assert "def row_get(" in lib_src
    assert "def columns_of(" in lib_src
    defined_in = [
        path.parent.name
        for path in (ROOT / "apps").glob("*/handler.py")
        if "def normalize_records(" in path.read_text(encoding="utf-8")
    ]
    assert defined_in == []


@pytest.mark.parametrize("app_id", ERROR_FIRST)
def test_error_first_carriers_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#312): error at slot 1, truncation flag at slot 2."""
    result = _call(app_id, MALFORMED)
    assert isinstance(result, tuple) and len(result) == 3
    assert result[0] is None          # empty result is None here
    assert isinstance(result[1], str) and result[1]
    assert result[2] is False


@pytest.mark.parametrize("app_id", TRUNCATION_FIRST)
def test_truncation_first_carriers_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#312): the tuple order is inverted — flag at slot 1."""
    result = _call(app_id, MALFORMED)
    assert isinstance(result, tuple) and len(result) == 3
    assert result[0] == []            # empty result is [] here, not None
    assert result[1] is False
    assert isinstance(result[2], str) and result[2]


def test_flaky_detector_fails_by_exception_known_baseline() -> None:
    """KNOWN BASELINE (#312): no error slot — malformed input raises."""
    with pytest.raises(ValueError):
        _call("flaky_detector", MALFORMED)


def test_evidence_synth_returns_bare_rows_known_baseline() -> None:
    """KNOWN BASELINE (#312): bad input silently falls back, no error/flag."""
    result = _call("evidence_synth", MALFORMED)
    assert isinstance(result, list)
    assert result == []


@pytest.mark.parametrize("app_id", ERROR_FIRST)
def test_error_first_over_cap_flag_at_slot_two_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#312): over-cap rows set truncation in slot 2."""
    result = _call(app_id, _over_cap_items(app_id))
    assert len(result) == 3
    assert isinstance(result[0], list) and len(result[0]) == 2
    assert result[1] == ""
    assert result[2] is True


@pytest.mark.parametrize("app_id", TRUNCATION_FIRST)
def test_truncation_first_over_cap_flag_at_slot_one_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#312): the same over-cap rows flag slot 1 instead."""
    result = _call(app_id, _over_cap_items(app_id))
    assert len(result) == 3
    assert isinstance(result[0], list) and len(result[0]) == 2
    assert result[1] is True
    assert result[2] == ""


def test_flaky_detector_over_cap_is_a_two_tuple_known_baseline() -> None:
    """KNOWN BASELINE (#312): no error slot, so arity itself diverges."""
    result = _call("flaky_detector", [{"text": str(i)} for i in range(5)])
    assert isinstance(result, tuple) and len(result) == 2
    assert isinstance(result[0], list) and len(result[0]) == 2
    assert result[1] is True
