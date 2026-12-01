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
calls on identical input that show the divergent verdicts. Pinned as FIXED: ``apps/_lib/records.py::get_dotted`` carries the one
contract and the three apps delegate through shape-preserving adapters.
The only deliberate behavior change is the restored depth cap where the old
code ignored it.
"""

from __future__ import annotations

import inspect

from app_check import ROOT

from apps.launch_decision.handler import _dotted as launch_dotted
from apps.run_compose.handler import _resolve as compose_resolve
from apps.run_diagnose.handler import _dotted as diagnose_dotted


def test_three_local_resolvers_with_divergent_contracts_known_baseline() -> None:
    """FIXED (#448): three thin adapters over one shared helper."""
    ld_src = inspect.getsource(launch_dotted)
    rd_src = inspect.getsource(diagnose_dotted)
    cr_src = inspect.getsource(compose_resolve)

    # launch_decision: (found, value) alias over the shared helper.
    assert "get_dotted(obj, path)" in ld_src
    # run_diagnose: (value, found) adapter; the depth cap is now enforced.
    assert "get_dotted(obj, path, max_depth=depth, allow_index=False)" in rd_src
    # run_compose: (value, found) adapter with the legacy empty-path shape.
    assert "get_dotted(obj, dotted)" in cr_src
    assert "(obj, True)" in cr_src

    # The shared dotted-path helper has landed in the gate-owned _lib.
    assert (ROOT / "apps" / "_lib" / "records.py").exists()
    records_src = (ROOT / "apps" / "_lib" / "records.py").read_text(encoding="utf-8")
    assert "def get_dotted" in records_src
    for src in (ld_src, rd_src, cr_src):
        assert "get_dotted" in src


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
    """FIXED (#448): shared contract, restored depth cap in run_diagnose."""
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
    assert launch_dotted(deep, path) == (False, None)  # shared 12-cap, fail closed
    assert diagnose_dotted(deep, path) == (None, False)  # restored depth=5 cap
    assert compose_resolve(deep, path) == (None, False)  # shared 12-cap
