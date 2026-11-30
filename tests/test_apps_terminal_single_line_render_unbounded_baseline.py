"""The terminal render bounds output by line count, never by line width (#468).

Issue #468 was filed against an in-flight terminal rewrite that raised the
per-stream cap to 200,000 chars via a ``max_output_chars`` config knob, so one
200,000-char line survived ``_render_stream`` and cost ~25k tokens on every
context rebuild. That rewrite is not in this tree: the cap is a fixed
``_MAX_OUTPUT_CHARS = 4000`` and there is no config knob or ``build_policy``.
The render defect is still live, though — ``_render_stream`` slices by line
count only (``stream_lines[:_MAX_RENDER_LINES]``) and appends each surviving
line verbatim with ``f"    {line}"``. A single capped line is therefore re-paid
in full on every turn, for the life of the tab.

Observation smokes, no wording snapshots: structural facts (no per-line width
cap) plus real calls showing one capped line renders verbatim and is re-rendered
identically on two consecutive context builds. Pinned as a KNOWN BASELINE so a
per-line width cap flips these. No app/core edits.
"""

from __future__ import annotations

import inspect
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app_check import install_app, make_services, stop_services

from apps.terminal import handler as terminal_handler
from apps.terminal.handler import TerminalHandler

BIG_LINE = "A" * 200000
WIDTH_SENTINEL = "A" * 3900  # comfortably wider than any few-hundred-char fix


def test_render_has_no_per_line_width_cap_known_baseline() -> None:
    """KNOWN BASELINE (#468): only a line COUNT bounds the rendered streams."""
    assert terminal_handler._MAX_OUTPUT_CHARS == 4000
    assert terminal_handler._MAX_RENDER_LINES == 120

    src = inspect.getsource(terminal_handler.generate_terminal_interface)
    assert "stream_lines[:_MAX_RENDER_LINES]" in src
    assert 'f"    {line}"' in src  # whole line, verbatim

    # No width constant, no per-line slice and no truncation on the render path.
    assert "_RENDER_LINE_CHARS" not in src
    assert "truncate_text" not in src
    assert "line truncated" not in src
    module_src = (Path(__file__).resolve().parent.parent / "apps" / "terminal" / "handler.py").read_text(
        encoding="utf-8"
    )
    assert "max_output_chars" not in module_src
    assert "build_policy" not in module_src


def test_single_capped_line_renders_verbatim_on_every_call_known_baseline() -> None:
    """KNOWN BASELINE (#468): the whole capped line survives each render."""
    capped, total, truncated = terminal_handler._cap_output(BIG_LINE)
    assert total == len(BIG_LINE)
    assert truncated is True
    assert len(capped) < len(BIG_LINE)

    params = {
        "_last_command": "echo big",
        "_last_stdout": capped,
        "_last_exit_code": 0,
        "_last_stdout_chars": total,
    }
    first = terminal_handler.generate_terminal_interface(params)
    second = terminal_handler.generate_terminal_interface(params)

    assert first == second
    assert WIDTH_SENTINEL in first  # no per-line width cap
    assert len(first) > 3900


def test_long_line_is_repaid_through_the_tab_on_every_rebuild_known_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """KNOWN BASELINE (#468): two context builds render the same huge line."""
    services, aid = make_services(tmp_path)
    try:
        services["alarm_scheduler"].stop()
        install_app(services, aid, "terminal")
        mgr = services["app_tab_mgr"]
        tab_id, _ = mgr.open_app(aid, "terminal", tab_label="Long", params={"command": "echo big"})

        def _big_output(argv, **kwargs):
            return SimpleNamespace(stdout=BIG_LINE, stderr="", returncode=0)

        monkeypatch.setattr(subprocess, "run", _big_output)

        result = TerminalHandler().execute({"command": "echo big", "_tab_label": "Long"})
        assert result["success"] is True
        assert result["stdout_chars"] == len(BIG_LINE)
        assert result["stdout_truncated"] is True

        # Apply the app-emitted tab update exactly as runner/simulator do, then
        # READ the rebuilt context twice, as the agent would on two turns.
        mgr.process_tab_operations(result, aid)
        first = mgr.refresh_interface(tab_id, agent_id=aid) or ""
        second = mgr.refresh_interface(tab_id, agent_id=aid) or ""

        assert first == second
        assert WIDTH_SENTINEL in first  # re-paid verbatim every turn
        assert len(first) > 3900
        assert "line truncated" not in first  # no per-line bound in this tree
    finally:
        stop_services(services)


def test_short_command_still_renders_losslessly_known_baseline() -> None:
    """Control (#468): a short line is unchanged by the unbounded renderer."""
    params = {
        "_last_command": "echo hi",
        "_last_stdout": "hi\nthere",
        "_last_exit_code": 0,
        "_last_stdout_chars": 7,
    }
    rendered = terminal_handler.generate_terminal_interface(params)
    assert "hi" in rendered and "there" in rendered
    assert "line truncated" not in rendered
