"""Three apps reimplement a dotted-path JSON resolver with divergent contracts (#448).

``launch_decision``, ``run_diagnose`` and ``run_compose`` each define a private
"walk a dot-separated path into a decoded JSON record" primitive. The three
contracts disagree on tuple order, list-index support, empty-path meaning and
depth bounding:

- ``launch_decision._dotted`` -> ``(found, value)``, dict + non-negative list
  indices, capped at 12 segments (``_MAX_FIELD_DEPTH``);
- ``run_diagnose._dotted`` -> ``(value, found)``, dict-only (an indexed path is
  reported missing), and its ``depth=5`` argument is never read;
- ``run_compose._resolve`` -> ``(value, found)``, list indices incl. negative,
  no depth cap, and an empty path resolves to the whole object.

These paths come from model JSON (``check.field``, ``source_path``) and decide
launch-gate status, bridge params and compose-merge winners, so the fork changes
what a human sees in the rebuilt tab every turn (agent.md rule 1).

Observation smokes, no wording snapshots: structural facts (three local defs,
no shared ``apps/_lib`` helper, tuple-order/depth differences) plus direct
calls on identical input that show the divergent verdicts. Pinned as a KNOWN
BASELINE so the gate's shared ``apps/_lib/records.py`` fix flips these. No app,
core or issue edits.
"""

from __future__ import annotations

import inspect

from app_check import ROOT

from apps.launch_decision.handler import _dotted as launch_dotted
from apps.run_compose.handler import _resolve as compose_resolve
from apps.run_diagnose.handler import _dotted as diagnose_dotted


def test_three_local_resolvers_with_divergent_contracts_known_baseline() -> None:
    """KNOWN BASELINE (#448): three private defs, no shared helper, disagree."""
    ld_src = inspect.getsource(launch_dotted)
    rd_src = inspect.getsource(diagnose_dotted)
    cr_src = inspect.getsource(compose_resolve)

    # launch_decision: (found, value), non-negative list index, depth-capped.
    assert "def _dotted(obj, path: str):" in ld_src
    assert "return False, None" in ld_src and "return True, cur" in ld_src
    assert "_MAX_FIELD_DEPTH" in ld_src
    # run_diagnose: (value, found), dict-only, `depth` declared but unused.
    assert "def _dotted(obj, path: str, depth: int = 5):" in rd_src
    assert "return None, False" in rd_src and "return cur, True" in rd_src
    assert "depth" not in rd_src.split("\n", 1)[1]
    # run_compose: (value, found), negative-capable index, no depth cap.
    assert "def _resolve(obj, dotted: str):" in cr_src
    assert "return (None, False)" in cr_src and "return (obj, True)" in cr_src
    assert "seg.lstrip('-').isdigit()" in cr_src

    # No shared dotted-path helper exists yet (the gate owns apps/_lib).
    # NOTE (batch-e2): apps/_lib/records.py now exists for #488/#549/#312,
    # but it deliberately carries no dotted-path resolver.
    assert (ROOT / "apps" / "_lib" / "records.py").exists()
    records_src = (ROOT / "apps" / "_lib" / "records.py").read_text(encoding="utf-8")
    assert "get_dotted" not in records_src
    assert "def dotted" not in records_src
    for src in (ld_src, rd_src, cr_src):
        assert "get_dotted" not in src


def test_indexed_path_yields_three_different_verdicts_known_baseline() -> None:
    """KNOWN BASELINE (#448): the same \"a.0.b\" path forks across the apps."""
    source = {"a": [{"b": 7}]}
    # launch_decision -> found, tuple order (found, value)
    assert launch_dotted(source, "a.0.b") == (True, 7)
    # run_compose -> found, but tuple order (value, found)
    assert compose_resolve(source, "a.0.b") == (7, True)
    # run_diagnose -> dict-only resolver reports the indexed path missing, so
    # _mode_bridge substitutes a rule default / records reason "missing".
    assert diagnose_dotted(source, "a.0.b") == (None, False)


def test_empty_and_over_deep_paths_confirm_the_fork_known_baseline() -> None:
    """KNOWN BASELINE (#448): empty-path and depth-cap semantics also diverge."""
    source = {"a": 1}
    assert launch_dotted(source, "") == (False, None)
    assert diagnose_dotted(source, "") == (None, False)
    whole, found = compose_resolve(source, "")  # (value, found) order
    assert found is True and whole is source  # empty path -> the whole object

    # A 13-segment path: only launch_decision enforces its 12-segment cap.
    deep: object = "z"
    for _ in range(13):
        deep = {"k": deep}
    path = ".".join(["k"] * 13)
    assert launch_dotted(deep, path) == (True, {"k": "z"})  # stopped at 12
    assert diagnose_dotted(deep, path) == ("z", True)  # depth=5 never read
    assert compose_resolve(deep, path) == ("z", True)  # no cap
