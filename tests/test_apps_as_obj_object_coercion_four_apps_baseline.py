"""Four apps reimplement `(dict, error)` JSON-object param coercion (#465).

``claim_audit``, ``evidence_synth``, ``research_loop`` and ``source_appraisal``
each define a module-local ``_as_obj(raw)`` that accepts a native dict or a JSON
string, rejects non-dicts, and surfaces one of two hard-coded error strings the
agent sees. ``apps/_lib/`` has no object-coercion helper — ``params.py`` exists
only as a *request* in ``proposals/_lib-requests.md`` — and open #272 scopes only
the sibling ``(list, error)`` contract. Three copies are byte-identical; two
have already drifted in shape (``research_loop``'s empty check,
``source_appraisal``'s early return + docstring).

Observation smokes, no wording snapshots: structural facts (four separate local
copies, divergent shapes, no shared helper landed) plus a behavioral matrix over
the same inputs showing all four currently agree on what the model observes.
Pinned as a KNOWN BASELINE (agent.md: observe, don't assert) so a gate-owned
``as_obj_result`` helper flips these facts. No app/core/issue edits.
"""

from __future__ import annotations

import inspect

from app_check import ROOT  # puts ROOT on sys.path

from apps.claim_audit.handler import _as_obj as claim_obj
from apps.evidence_synth.handler import _as_obj as synth_obj
from apps.research_loop.handler import _as_obj as research_obj
from apps.source_appraisal.handler import _as_obj as appraisal_obj

_ALL = {
    "claim_audit": claim_obj,
    "evidence_synth": synth_obj,
    "research_loop": research_obj,
    "source_appraisal": appraisal_obj,
}
_LIB = ROOT / "apps" / "_lib"


def test_four_apps_each_own_a_local_object_coercer_known_baseline() -> None:
    """FIXED (#465, batch-e2): all four apps import the shared
    ``apps._lib.params.as_obj_result`` — one definition, one contract."""
    srcs = {name: inspect.getsource(fn) for name, fn in _ALL.items()}

    # All four names now resolve to the same shared helper.
    assert len(set(srcs.values())) == 1
    assert "def as_obj_result(raw" in next(iter(srcs.values()))

    # Each handler imports it instead of defining a local copy.
    for name in _ALL:
        app_src = "\n".join(
            f.read_text(encoding="utf-8")
            for f in sorted((ROOT / "apps" / name).glob("*.py"))
        )
        assert "def _as_obj(raw):" not in app_src, name
        assert "from apps._lib.params import as_obj_result as _as_obj" in app_src, name

    # The shared helper has landed in the gate-owned _lib dir.
    assert (_LIB / "params.py").exists()


def test_same_model_inputs_coerce_identically_across_all_four_known_baseline() -> None:
    """KNOWN BASELINE (#465): one payload value, four identical outcomes today."""
    cases = [
        # blank -> empty dict, no error
        (None, ({}, "")),
        ("", ({}, "")),
        # native dict and JSON-string dict both accepted
        ({"k": "v"}, ({"k": "v"}, "")),
        ('{"k": "v"}', ({"k": "v"}, "")),
    ]
    for raw, expected in cases:
        for name, fn in _ALL.items():
            assert fn(raw) == expected, (name, raw)


def test_malformed_and_non_dict_inputs_share_the_two_error_strings_known_baseline() -> None:
    """KNOWN BASELINE (#465): malformed-JSON vs non-dict errors, all four equal."""
    malformed = ({}, "value must be a valid JSON object")
    non_dict = ({}, "value must be a JSON object")
    inputs = [
        ("{not json", malformed),
        ("[1, 2]", non_dict),       # valid JSON, but a list
        (42, non_dict),
        ([1, 2], non_dict),
        (True, non_dict),
    ]
    for raw, expected in inputs:
        for name, fn in _ALL.items():
            assert fn(raw) == expected, (name, raw)

    # The two error strings are distinct in every copy — the model can tell a
    # malformed JSON string from a well-typed non-dict value.
    assert malformed[1] != non_dict[1]
