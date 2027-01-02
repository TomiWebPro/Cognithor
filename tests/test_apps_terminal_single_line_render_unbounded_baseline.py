"""The terminal render bounds width per line, not only line count (#468).

A single 200,000-char stdout line used to survive ``_render_stream`` verbatim
(only the 120-line count was bounded), so one line cost ~25k tokens on every
context rebuild for the life of the tab. ``_cap_render_line`` now clips each
rendered line to ``_RENDER_LINE_CHARS`` and appends ``line truncated``.

Observation smokes, no wording snapshots: structural constants plus real calls
showing a capped line is bounded, stable across two context builds, and a short
line is still rendered losslessly.
"""

from __future__ import annotations

import inspect
from pathlib import Path

from app_check import install_app, make_services, stop_services

from apps.terminal import handler as terminal_handler
from apps.terminal.handler import TerminalHandler

BIG_LINE = "A" * 200000
WIDTH_SENTINEL = "A" * 3900  # comfortably wider than the per-line cap


class _BigOutputStream:
    """Pipe stand-in: read(n) takes at most n chars of the 200k line."""

    def __init__(self, data: str) -> None:
        self._data = data

    def read(self, n: int = -1):
        chunk, self._data = self._data[:n], self._data[n:]
        return chunk

    def close(self) -> None:
        pass


class _BigOutputPopen:
    pid = 424242
    returncode = 0

    def __init__(self) -> None:
        self.stdout = _BigOutputStream(BIG_LINE)
        self.stderr = _BigOutputStream("")

    def wait(self, timeout=None):
        return 0

    def poll(self):
        return 0

    def kill(self) -> None:
        pass


def test_render_bounds_each_line_width() -> None:
    """#468 fixed: a per-line width cap sits on the render path."""
    assert terminal_handler._MAX_RENDER_LINES == 120
    assert terminal_handler._RENDER_LINE_CHARS == 300

    src = inspect.getsource(terminal_handler.generate_terminal_interface)
    # Batch-e1 tightened the stream preview to 8 lines (stricter than the
    # original _MAX_RENDER_LINES slice); the width cap still applies per line.
    assert "stream_lines[:3]" in src and "stream_lines[-5:]" in src
    assert "_cap_render_line(line)" in src
    assert "line truncated" in terminal_handler._RENDER_LINE_MARKER

    # The 200k ceiling is a policy cap, not a licence to render one huge line.
    policy = terminal_handler.build_policy({"max_output_chars": 200000})
    assert policy["max_output_chars"] == 200000
    assert policy["max_output_chars"] > terminal_handler._RENDER_LINE_CHARS


def test_single_capped_line_is_bounded_on_every_render() -> None:
    """The capped line renders clipped, identically on repeated calls."""
    ends = terminal_handler._Ends(4000)
    ends.add(BIG_LINE)
    capped, total = ends.text(), ends.total
    assert total == len(BIG_LINE)
    assert ends.truncated is True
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
    assert WIDTH_SENTINEL not in first
    assert "line truncated" in first
    assert len(first) < 3900


def test_long_line_is_bounded_through_the_tab_on_every_rebuild(
    tmp_path: Path, monkeypatch
) -> None:
    """Two context builds render the bounded line, not the 200k body."""
    services, aid = make_services(tmp_path)
    try:
        services["alarm_scheduler"].stop()
        install_app(services, aid, "terminal")
        mgr = services["app_tab_mgr"]
        tab_id, _ = mgr.open_app(aid, "terminal", tab_label="Long", params={"command": "whoami"})

        monkeypatch.setattr(terminal_handler.subprocess, "Popen", lambda *a, **k: _BigOutputPopen())

        result = TerminalHandler().execute({"command": "whoami", "_tab_label": "Long"})
        assert result["success"] is True
        # Issue #305: the parent never holds the 200k line, it only counts it,
        # and the render bound (#468) still clips the rebuilt tab on every turn.
        assert result["stdout_chars"] == len(BIG_LINE)
        assert len(result["stdout"]) <= terminal_handler._DEFAULT_MAX_OUTPUT_CHARS
        assert result["stdout_truncated"] is True

        # Apply the app-emitted tab update exactly as runner/simulator do, then
        # READ the rebuilt context twice, as the agent would on two turns.
        mgr.process_tab_operations(result, aid)
        first = mgr.refresh_interface(tab_id, agent_id=aid) or ""
        second = mgr.refresh_interface(tab_id, agent_id=aid) or ""

        assert first == second
        assert WIDTH_SENTINEL not in first
        assert "line truncated" in first
        assert len(first) < 3900
    finally:
        stop_services(services)


def test_short_command_still_renders_losslessly() -> None:
    """Control: a short line is unchanged by the per-line cap."""
    params = {
        "_last_command": "echo hi",
        "_last_stdout": "hi\nthere",
        "_last_exit_code": 0,
        "_last_stdout_chars": 7,
    }
    rendered = terminal_handler.generate_terminal_interface(params)
    assert "hi" in rendered and "there" in rendered
    assert "line truncated" not in rendered
