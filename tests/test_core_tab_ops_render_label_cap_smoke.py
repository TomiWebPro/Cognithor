"""core/app/app_manager.py tab ops: the render-time tab-label cap (#242).

A sibling pins the same cap at the ``open_app`` choke point. This smoke
closes the other half of the contract: a label already stored on a tab (written
by an older build, or set directly in the DB) is capped again when the
interface is generated, both in ``_generate_interface`` itself and in the
assembled ``get_agent_context`` path — so an unbounded stored header can never
inflate every rebuilt context.

Observations are stored label lengths and prefix/tail membership, never
rendered wording or log text.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app.app_manager import (
    _MAX_TAB_LABEL_CHARS as CAP,
    _TAB_LABEL_TRUNCATION_SUFFIX as SUFFIX,
    _cap_tab_label,
)
from log_service import DbLogHandler

LONG = "L" * (CAP * 2)
CAPPED = "L" * (CAP - len(SUFFIX)) + SUFFIX


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


@pytest.mark.parametrize("length", [CAP - 1, CAP, CAP + 1, CAP + 80])
def test_cap_tab_label_length_boundary(length) -> None:
    """Strings over the bound are truncated; shorter ones are untouched."""
    label = "x" * length
    capped = _cap_tab_label(label)
    assert len(capped) == min(length, CAP)
    if length > CAP:
        assert capped.endswith(SUFFIX)
        assert capped.startswith("x" * (CAP - len(SUFFIX)))
        assert label not in capped
    else:
        assert capped == label


@pytest.mark.parametrize("value", [12345, ["x"], {"k": "v"}])
def test_cap_tab_label_coerces_non_strings_to_empty(value) -> None:
    """Parity (#485): the choke point coerces non-strings so the SQLite bind
    in open_app can never raise ProgrammingError and abort the turn."""
    assert _cap_tab_label(value) == ""


def test_cap_tab_label_passes_none_through() -> None:
    """Parity (#485): an omitted label (None) still stores as NULL."""
    assert _cap_tab_label(None) is None


def test_generate_interface_caps_a_long_label_at_render_time() -> None:
    """A stored overlong label is bounded before it reaches a handler."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            rendered = services["app_tab_mgr"]._generate_interface(
                "__context_window__",
                {"used_tokens": 1, "max_tokens": 4096},
                tab_label=LONG,
                is_persistent=True,
            )
            assert CAPPED in rendered
            assert LONG not in rendered
            assert len(rendered) < len(LONG)
        finally:
            stop_services(services)


def test_assembled_context_caps_a_stored_overlong_label() -> None:
    """A long label written straight into a tab row cannot bloat the context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            context = services["app_tab_mgr"].get_agent_context(
                agent_id, show_context_window=True,
            )
            cw = next(t for t in services["app_tab_mgr"].list_open_apps(agent_id)
                      if t.app_id == "__context_window__")
            # Simulate a label persisted by a build without the cap.
            services["svc"].execute(
                "UPDATE agent_open_apps SET tab_label = ? WHERE id = ?",
                (LONG, cw.id),
            )
            rebuilt = services["app_tab_mgr"].get_agent_context(
                agent_id, show_context_window=True,
            )
            assert context  # a normal turn still assembles a context
            assert CAPPED in rebuilt
            assert LONG not in rebuilt
        finally:
            stop_services(services)
