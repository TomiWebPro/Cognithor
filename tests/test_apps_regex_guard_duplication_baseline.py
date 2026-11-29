"""Four apps carry local copies of the ReDoS guard / bounded-search wrapper (#284).

Builders may not edit ``apps/_lib/`` (gate-owned, COORDINATION.md:24). Every
regex-bearing app therefore keeps its own static catastrophic-pattern vetter
and SIGALRM-backed ``_regex_search``; the copies have already drifted:

* ``field_extract`` / ``run_diagnose`` compile the same ``_NESTED_QUANT_RE``;
  ``code_grep`` / ``csv_table`` use a per-group-stack ``_catastrophic_regex``
  instead (three expressions of one policy).
* ``field_extract`` / ``code_grep`` / ``csv_table`` expose
  ``_regex_search(pattern, text, flags, deadline)`` and honor ``flags``;
  ``run_diagnose`` exposes ``_regex_search(pattern, text, deadline)`` and
  calls ``re.search(pattern, text)`` with no flags at all.

``proposals/_lib-requests.md`` already files a ``regex_guard`` request (under
#208), but gate has not landed ``apps/_lib/regex_guard.py``, so there is no
shared implementation to migrate onto yet.

Observation smokes: structural facts plus one benign bounded search per app.
No rendered wording, ids or timestamps. Pinned as a KNOWN BASELINE so a
gate-landed shared helper flips these assertions. No app/core edits.
"""

from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path

import pytest

from app_check import check_manifest

ROOT = Path(__file__).resolve().parent.parent

CARRIERS = ("code_grep", "csv_table", "field_extract", "run_diagnose")
NESTED_RE_CARRIERS = ("field_extract", "run_diagnose")
STACK_VETTER_CARRIERS = ("code_grep", "csv_table")
FLAGS_CARRIERS = ("code_grep", "csv_table", "field_extract")


def _source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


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


def test_no_shared_regex_guard_landed_known_baseline() -> None:
    """KNOWN BASELINE (#284): gate has not landed apps/_lib/regex_guard.py and
    no handler imports it, so all four copies remain local.
    """
    assert not (ROOT / "apps" / "_lib" / "regex_guard.py").exists()
    for handler in (ROOT / "apps").glob("*/handler.py"):
        assert "from apps._lib.regex_guard import" not in handler.read_text(
            encoding="utf-8"
        ), handler.name


def test_proposal_already_requests_regex_guard_known_baseline() -> None:
    """KNOWN BASELINE (#284): the missing-helper request was filed under #208
    with both guard symbols, but the gate-owned module is still absent — the
    duplication has a sanctioned migration path that has not been walked.
    """
    proposal = (ROOT / "proposals" / "_lib-requests.md").read_text(encoding="utf-8")
    assert "apps/_lib/regex_guard.py" in proposal
    assert "def bounded_search(" in proposal
    assert "def catastrophic_regex(" in proposal


@pytest.mark.parametrize("app_id", CARRIERS)
def test_each_app_carries_local_bounded_search_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#284): every carrier defines its own SIGALRM timeout
    class and bounded ``_regex_search`` rather than importing a shared one.
    """
    mod = _handler(app_id)
    src = _source(app_id)
    assert callable(mod._regex_search)
    assert issubclass(mod._RegexTimeout, Exception)
    assert callable(mod._raise_regex_timeout)
    assert "def _regex_search(" in src
    assert "signal.setitimer(signal.ITIMER_REAL" in src
    assert "from apps._lib.regex_guard import" not in src


def test_two_apps_carry_the_same_nested_quantifier_guard_known_baseline() -> None:
    """KNOWN BASELINE (#284): field_extract and run_diagnose compile the same
    catastrophic-pattern regex (only the quote style differs), so the guard
    itself is literally duplicated.
    """
    patterns = []
    for app_id in NESTED_RE_CARRIERS:
        src = _source(app_id)
        line = next(l for l in src.splitlines() if "_NESTED_QUANT_RE = re.compile(" in l)
        patterns.append(line.replace('"', "'"))
    assert patterns[0] == patterns[1]


@pytest.mark.parametrize("app_id", STACK_VETTER_CARRIERS)
def test_code_grep_and_csv_table_use_a_different_vetter_known_baseline(
    app_id: str,
) -> None:
    """KNOWN BASELINE (#284): these two express the same safety policy a third
    way — a nested-group stack walker with ``_GROUP_QUANTS``, not the compiled
    ``_NESTED_QUANT_RE`` its siblings use.
    """
    src = _source(app_id)
    assert "def _catastrophic_regex(" in src
    assert "_GROUP_QUANTS =" in src
    assert "_NESTED_QUANT_RE" not in src


def test_run_diagnose_bounded_search_drifts_on_flags_known_baseline() -> None:
    """KNOWN BASELINE (#284): the copied wrappers have already drifted — three
    apps accept and forward ``flags``; run_diagnose has no ``flags`` parameter
    and calls ``re.search`` without it, so one safety policy behaves differently
    depending on which app the human rehearses.
    """
    signatures = {app: inspect.signature(_handler(app)._regex_search) for app in CARRIERS}
    for app_id in FLAGS_CARRIERS:
        assert "flags" in signatures[app_id].parameters, app_id
    assert "flags" not in signatures["run_diagnose"].parameters
    assert "return re.search(pattern, text)" in _source("run_diagnose")
    assert "return re.search(pattern, text, flags)" not in _source("run_diagnose")
    for app_id in FLAGS_CARRIERS:
        assert "return re.search(pattern, text, flags)" in _source(app_id), app_id


@pytest.mark.parametrize("app_id", CARRIERS)
def test_benign_bounded_search_returns_a_match_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#284): observe the local wrapper's contract on a benign
    pattern so a shared-helper migration must preserve it. ``flags`` is passed
    only where the signature accepts it.
    """
    import time

    mod = _handler(app_id)
    kwargs = {"flags": 0} if app_id in FLAGS_CARRIERS else {}
    match = mod._regex_search(
        r"hello", "say hello world", deadline=time.monotonic() + 5, **kwargs
    )
    assert match is not None
    assert match.group(0) == "hello"
