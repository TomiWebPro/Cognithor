"""Explicit `null` config precedence has forked across handlers (#419).

`code_scan` and 13 siblings resolve a cap with
`params.get(k, cfg.get(k, default))`: the agent owner's configured value is
consulted only when the key is ABSENT. A model emitting `{"max_findings": null}`
therefore falls through to `_coerce_int(None, default, ...)`, which returns the
built-in default and silently discards the configured cap. `run_diagnose`,
`launch_decision` and `plan_rehearsal` instead consult config when the param is
`None`, so the very same null keeps the cap. Two policies for one command shape
are already live, and the cap changes what a human sees on every context rebuild
(state is tabs, agent.md rule 1).

Observation smokes, never rendered wording: structural facts (the two resolver
shapes plus the coercer's None->default branch) and one functional execute per
policy — a configured cap of 1 is honored with the key absent, discarded in
`code_scan` but kept in `run_diagnose` when the model sends explicit null.
Pinned as a KNOWN BASELINE so converging on one policy flips these. No app,
shared-lib, core or issue edits.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_check import ROOT

from apps.code_scan.handler import execute_code_scan
from apps.run_diagnose.handler import execute_run_diagnose

LINT_LINES = "\n".join(
    f"a.py:{i}:1: F401 unused import i{i}" for i in range(1, 6)
)


def _source(app_id: str) -> str:
    return (Path(ROOT) / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def test_pattern_a_resolver_and_coercer_known_baseline() -> None:
    """KNOWN BASELINE (#419): absent-only config lookup + None->default coercer.

    Issue #349 split the handler: dispatch still lives in ``handler.py``
    while the coercer lives in the shared ``_shared`` module. Both halves
    are read so the pinned contract survives the split.
    """
    src = _source("code_scan")
    assert 'params.get("max_findings", cfg.get("max_findings", DEF_MAX_FIND))' in src
    shared = (Path(ROOT) / "apps" / "code_scan" / "_shared.py").read_text(encoding="utf-8")
    assert "except (TypeError, ValueError): n = d" in shared  # _coerce_int(None, d, ...) -> d


def test_pattern_b_resolver_known_baseline() -> None:
    """KNOWN BASELINE (#419): the minority apps consult config on explicit null."""
    src = _source("run_diagnose")
    assert "if p.get('max_rows') is None:" in src
    assert "rc = _clamp(cfg.get('max_rows'), 20, 1, 60)" in src


def test_code_scan_discards_configured_cap_on_explicit_null_known_baseline() -> None:
    """KNOWN BASELINE (#419): null yields 5 findings; absent yields the config's 1."""
    cfg = {"max_findings": 1}

    def count(**extra):
        return execute_code_scan(
            {"mode": "lint", "text": LINT_LINES, **extra}, cfg
        )["finding_count"]

    assert count() == 1                   # key absent -> configured cap honored
    assert count(max_findings=None) == 5  # explicit null -> config discarded, default 60
    assert count(max_findings=2) == 2     # a real value still wins


def test_run_diagnose_honors_configured_cap_on_explicit_null_known_baseline() -> None:
    """KNOWN BASELINE (#419): the same null keeps the config's 1-row cap here."""
    expect = json.dumps({"required": {k: "number" for k in "abcde"}})
    opts = json.dumps({"result": {k: "x" + str(i) for i, k in enumerate("abcde", 1)}})
    cfg = {"max_rows": 1}

    def rows(agent_id: str, **extra) -> int:
        params = {
            "mode": "check", "expect_json": expect, "opts_json": opts,
            "agent_id": agent_id, "_app_config": cfg, **extra,
        }
        return len(execute_run_diagnose(params).get("rows") or [])

    assert rows("obs419-absent") == 1                    # key absent -> config honored
    assert rows("obs419-null", max_rows=None) == 1      # explicit null -> still honored (Pattern B)
    assert rows("obs419-explicit", max_rows=5) == 5     # a real value still wins
