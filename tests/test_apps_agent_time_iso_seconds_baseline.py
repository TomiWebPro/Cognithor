"""Five apps reimplement agent-time ISO-seconds serialization (#281).

Issue #281: ``agent_chat``, ``agent_mail``, ``cron_job``, ``notify`` and
``reminder`` each carry a byte-identical local ``_fmt(dt)`` returning
``dt.isoformat(timespec="seconds")``. This is a cross-app wire format — it is
handed to ``ctx.set_alarm``, persisted as ``next_run`` / ``due_at`` /
``created_at`` and parsed back with ``datetime.fromisoformat`` and compared
lexicographically. Whole-second precision is exactly what keeps write →
persist → parse → order in agreement. COORDINATION.md:5 forbids apps importing
each other, and no ``iso_seconds`` helper exists in ``apps/_lib/`` (there is
not even a ``schedule.py`` yet), so there is no authoritative place to fix a
drift. ``run_control`` has a different ``_fmt`` that must NOT be migrated.

Observation smokes: structural facts plus real ``_fmt`` calls on a
microsecond-bearing datetime, observing the whole-second wire form and its
round-trip. Pinned as a KNOWN BASELINE so a gate-landed helper migration flips
these assertions. No app/core edits.
"""

from __future__ import annotations

import datetime
import importlib.util
from pathlib import Path

import pytest

from app_check import check_manifest

ROOT = Path(__file__).resolve().parent.parent

# The five carriers named in issues/281 (identical _fmt bodies).
FMT_APPS = ("agent_chat", "agent_mail", "cron_job", "notify", "reminder")

# run_control's _fmt is a numeric coercion, a different transform.
OUTLIER_APP = "run_control"


def _source(app_id: str) -> str:
    return (ROOT / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def _handler(app_id: str):
    spec = importlib.util.spec_from_file_location(
        f"iso_seconds_baseline_{app_id}", ROOT / "apps" / app_id / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("app_id", FMT_APPS)
def test_manifest_valid(app_id: str) -> None:
    """Control (#281): every observation stays anchored to a real app."""
    assert check_manifest(app_id) == []


@pytest.mark.parametrize("app_id", FMT_APPS)
def test_each_app_carries_its_own_iso_seconds_formatter_known_baseline(app_id: str) -> None:
    """FIXED (#281, batch-e2): the serializer now lives once in
    ``apps/_lib/schedule.py``; each handler aliases it as ``_fmt``.
    """
    src = _source(app_id)
    assert "def _fmt(dt: datetime.datetime) -> str:" not in src, app_id
    assert "from apps._lib.schedule import iso_seconds as _fmt" in src, app_id


def test_no_shared_iso_seconds_helper_exists_known_baseline() -> None:
    """FIXED (#281, batch-e2): gate helper landed as ``apps/_lib/schedule.py``
    exposing exactly one ``iso_seconds`` definition.
    """
    assert (ROOT / "apps" / "_lib" / "schedule.py").exists()
    defined_in = [
        handler.parent.name
        for handler in sorted((ROOT / "apps").glob("*/handler.py"))
        if "def iso_seconds(" in handler.read_text(encoding="utf-8")
    ]
    assert defined_in == []
    lib_src = (ROOT / "apps" / "_lib" / "schedule.py").read_text(encoding="utf-8")
    assert "def iso_seconds(dt: datetime.datetime) -> str:" in lib_src
    assert 'return dt.isoformat(timespec="seconds")' in lib_src


@pytest.mark.parametrize("app_id", FMT_APPS)
def test_fmt_round_trips_whole_seconds_known_baseline(app_id: str) -> None:
    """KNOWN BASELINE (#281): a microsecond-bearing datetime is emitted at
    whole-second precision and parses back to the truncated instant — the
    invariant the persistent alarm/reminder wire format relies on.
    """
    now = datetime.datetime(2026, 11, 29, 16, 25, 55, 123456)
    rendered = _handler(app_id)._fmt(now)
    assert rendered == "2026-11-29T16:25:55"
    assert datetime.datetime.fromisoformat(rendered) == now.replace(microsecond=0)


def test_run_control_fmt_is_a_different_transform_known_baseline() -> None:
    """KNOWN BASELINE (#281): ``run_control._fmt`` coerces a numeric value —
    it is not the ISO-seconds serializer and must not be migrated.
    """
    src = _source(OUTLIER_APP)
    assert "def _fmt(value) -> str:" in src
    assert "float(value)" in src
    assert 'isoformat(timespec="seconds")' not in src
