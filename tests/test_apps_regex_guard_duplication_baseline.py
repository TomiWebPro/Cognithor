"""Four apps share one ReDoS guard / bounded-search wrapper (#284).

``code_grep``, ``csv_table``, ``field_extract`` and ``run_diagnose`` used to
keep their own vetter and SIGALRM-backed search, and the copies had drifted.
The search, the timeout type and the vetters now live in
``apps/_lib/regex.py`` (not the ``regex_guard.py`` first proposed).
All four use the same vetter, ``has_nested_quant``.
The file keeps its original name.

Observation smokes: structural facts plus one benign bounded search per app.
No rendered wording, ids or timestamps.
"""

from __future__ import annotations

import importlib.util
import inspect
import re
import time
from pathlib import Path

import pytest

from app_check import check_manifest
from apps._lib import regex as shared_regex

ROOT = Path(__file__).resolve().parent.parent

CARRIERS = ("code_grep", "csv_table", "field_extract", "run_diagnose")
NESTED_RE_CARRIERS = ("field_extract", "run_diagnose")
STACK_VETTER_CARRIERS = ("code_grep", "csv_table")


def _source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def _app_source(app_id: str) -> str:
    """All modules of an app; run_diagnose keeps its guard outside handler.py."""
    return "\n".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "apps" / app_id).glob("*.py")
    )


def _handler(app_id: str):
    spec = importlib.util.spec_from_file_location(
        f"regex_guard_baseline_{app_id}", ROOT / "apps" / app_id / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("app_id", CARRIERS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#284): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", CARRIERS)
def test_shared_regex_guard_is_the_only_guard(app_id: str) -> None:
    """#284: every app imports the shared module and no second one exists."""
    assert "from apps._lib.regex import" in _app_source(app_id)
    assert not (ROOT / "apps" / "_lib" / "regex_guard.py").exists()


def test_proposal_already_requests_regex_guard_known_baseline() -> None:
    """#284: the original request, filed under #208, named both guard symbols."""
    proposal = (ROOT / "proposals" / "_lib-requests.md").read_text(encoding="utf-8")
    assert "apps/_lib/regex_guard.py" in proposal
    assert "def bounded_search(" in proposal
    assert "def catastrophic_regex(" in proposal


@pytest.mark.parametrize("app_id", CARRIERS)
def test_each_app_uses_the_shared_bounded_search(app_id: str) -> None:
    """#284: no app arms its own SIGALRM timer or defines its own timeout."""
    src = _app_source(app_id)
    assert "from apps._lib.regex import bounded_search" in src
    assert "from apps._lib.regex import RegexTimeout" in src
    assert "signal.setitimer" not in src
    assert "class _RegexTimeout" not in src


def test_two_apps_use_the_same_nested_quantifier_guard() -> None:
    """field_extract and run_diagnose let ``((a+))+`` through with their own one."""
    for app_id in NESTED_RE_CARRIERS:
        src = _app_source(app_id)
        assert "from apps._lib.regex import has_nested_quant" in src, app_id
        assert "NESTED_QUANT_RE" not in src, app_id
    for pattern in ("(a+)+", "((a+))+", "((a|b)c)*"):
        assert shared_regex.has_nested_quant(pattern), pattern
    for pattern in ("(a)+", r"(\d{4})-(\d{2})", r"(\+)+"):
        assert not shared_regex.has_nested_quant(pattern), pattern


@pytest.mark.parametrize("app_id", STACK_VETTER_CARRIERS)
def test_code_grep_and_csv_table_use_the_shared_stack_vetter(app_id: str) -> None:
    """#284: the nested-group walker is shared too, and catches ``((a+))+``."""
    src = _app_source(app_id)
    assert "from apps._lib.regex import has_nested_quant" in src
    assert "def _catastrophic_regex(" not in src
    assert shared_regex.has_nested_quant("((a+))+")
    assert not shared_regex.has_nested_quant("(a)+")


def test_flags_reach_the_shared_search() -> None:
    """#284: the shared search honours ``flags``. run_diagnose keeps a thin
    wrapper without a ``flags`` parameter because its check takes none.
    """
    assert "flags" in inspect.signature(shared_regex.bounded_search).parameters
    assert "flags=flags" in _source("field_extract")
    from apps.run_diagnose._shared import _regex_search

    assert "flags" not in inspect.signature(_regex_search).parameters
    match = shared_regex.bounded_search(
        "hello", "say HELLO", flags=re.IGNORECASE, deadline=time.monotonic() + 5
    )
    assert match is not None


@pytest.mark.parametrize("app_id", CARRIERS)
def test_benign_bounded_search_returns_a_match(app_id: str) -> None:
    """#284: each app's search entry point still matches a benign pattern."""
    if app_id == "run_diagnose":
        from apps.run_diagnose._shared import _regex_search as search
    else:
        search = _handler(app_id)._bounded_search
    match = search(r"hello", "say hello world", deadline=time.monotonic() + 5)
    assert match is not None
    assert match.group(0) == "hello"


def test_field_extract_refuses_a_pattern_nested_in_two_groups() -> None:
    from apps.field_extract.handler import FieldExtractHandler

    result = FieldExtractHandler().execute({
        "text": "a" * 40 + "!", "fields_json": '[{"name": "x", "pattern": "((a+))+$"}]',
    })
    assert "nested quantifiers" in str(result)
