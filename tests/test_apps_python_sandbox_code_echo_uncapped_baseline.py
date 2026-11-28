"""Uncapped model-supplied code echo in the python_sandbox tab (#308).

``generate_python_sandbox_interface`` appends up to eight model-supplied
``code`` lines verbatim with no per-line character cap
(``apps/python_sandbox/handler.py:370-378``), then returns the
``build_interface`` result with no final ``truncate_lines`` guard (``:408-415``).
Unlike the strictly capped stdout path, a single very long code line therefore
renders in full. Because state is tabs and not a transcript (agent.md rule 1),
``generate_interface()`` re-runs on this tab on every context rebuild, so the
oversized echo is re-sent to the model every turn; the global char budget (#041)
only collapses the whole tab, making it unobservable exactly when it is largest.

Observation smokes: structural facts only (a unique long sentinel survives into
the rendered interface byte-for-byte, and the interface grows with it; eight
oversized lines are all echoed), never interface wording. The uncapped echo is
pinned as a KNOWN BASELINE so either a per-line cap or a final render cap flips
these assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

LONG_LINE = "Q" * 5000
SHORT_LINE = "brief"
LINE_CHARS = 260  # above the ~200-char cap a fix would apply


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _render_code(services, aid, label: str, code: str) -> str:
    """Open a fresh python_sandbox tab and render it with ``code`` in params."""
    tab_id, _ = services["app_tab_mgr"].open_app(
        aid, "python_sandbox", tab_label=label, params={"code": code}
    )
    return services["app_tab_mgr"].refresh_interface(tab_id, agent_id=aid) or ""


def test_long_code_line_is_echoed_verbatim_without_render_cap() -> None:
    """KNOWN BASELINE (#308): a 5000-char code line reaches the tab in full."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "python_sandbox")
            short = _render_code(services, aid, "short", SHORT_LINE)
            long_ = _render_code(services, aid, "long", LONG_LINE)

            # The whole sentinel survives byte-for-byte: no per-line char cap.
            assert LONG_LINE in long_
            # No final render cap collapsed the interface (contrast #041).
            assert len(long_) > len(short) + 4000
            # Structural marker: the line count of the rendered tab grows too.
            assert len(long_.splitlines()) >= len(short.splitlines())
        finally:
            stop_services(services)


def test_eight_oversized_code_lines_are_all_echoed_verbatim() -> None:
    """KNOWN BASELINE (#308): up to 8 lines are echoed with no per-line cap.

    A per-line ``truncate_text`` fix would keep only ~200 chars of each sentinel,
    flipping the verbatim-presence assertions; a final render cap would drop
    the longer lines entirely.
    """
    sentinels = [f"{i:02d}" + ("L" * LINE_CHARS) for i in range(9)]
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "python_sandbox")
            rendered = _render_code(services, aid, "nine", "\n".join(sentinels))

            # Each of the first 8 over-cap lines is echoed in full.
            for sentinel in sentinels[:8]:
                assert sentinel in rendered
            # Only 8 lines are shown; the 9th is summarized, not echoed.
            assert sentinels[8] not in rendered
        finally:
            stop_services(services)
