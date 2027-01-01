"""The python_sandbox tab bounds its echo of model-supplied code (#308).

``generate_python_sandbox_interface`` shows up to eight lines of ``code``.
State is tabs and not a transcript (agent.md rule 1), so ``generate_interface()``
re-runs on this tab on every context rebuild and each echoed line must be
capped. The file keeps its original name.

Structural only (the start of a unique sentinel is shown, the rest is not),
never interface wording.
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
LINE_CHARS = 260  # above the 200-char per-line cap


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


def test_long_code_line_is_echoed_capped() -> None:
    """#308: only the start of a 5000-char code line reaches the tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "python_sandbox")
            short = _render_code(services, aid, "short", SHORT_LINE)
            long_ = _render_code(services, aid, "long", LONG_LINE)

            assert SHORT_LINE in short
            assert LONG_LINE[:100] in long_
            assert LONG_LINE[:201] not in long_
            assert len(long_) < len(short) + 600
        finally:
            stop_services(services)


def test_eight_oversized_code_lines_are_each_capped() -> None:
    """#308: up to 8 lines are shown, each cut; the 9th is only counted."""
    sentinels = [f"{i:02d}" + ("L" * LINE_CHARS) for i in range(9)]
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "python_sandbox")
            rendered = _render_code(services, aid, "nine", "\n".join(sentinels))

            # Each of the first 8 over-cap lines is shown, but only its start.
            for sentinel in sentinels[:8]:
                assert sentinel[:100] in rendered
                assert sentinel[:201] not in rendered
            # Only 8 lines are shown; the 9th is summarized, not echoed.
            assert sentinels[8][:100] not in rendered
        finally:
            stop_services(services)
