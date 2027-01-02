"""A command runs to its end, and both ends of what it printed are kept."""

from __future__ import annotations

import sys
import time

import pytest

from apps.terminal import handler as terminal

ANY = {"mode": "unrestricted", "allow_shell": False, "extra_binaries": "python"}


def _run(tmp_path, code: str, timeout_ms: int = 20_000, **config) -> dict:
    script = tmp_path / "script.py"
    script.write_text(code, encoding="utf-8")
    python = sys.executable.replace("\\", "/")
    return terminal.execute_command(
        f'"{python}" "{script.as_posix()}"', timeout_ms=timeout_ms,
        app_config=ANY | {"working_dir": str(tmp_path)} | config,
    )


def test_the_reason_at_the_end_of_a_long_output_is_kept(tmp_path):
    result = _run(tmp_path, (
        "import sys\n"
        "print('first line')\n"
        "for i in range(3000): print('ok', i, '.' * 30)\n"
        "print('FAILED test_x: the reason')\n"
        "sys.exit(3)\n"
    ))
    assert result["success"] is True, result["error"] if "error" in result else result
    assert result["exit_code"] == 3
    assert result["stdout"].startswith("first line")
    assert result["stdout"].rstrip().endswith("FAILED test_x: the reason")
    assert "[truncated]" in result["stdout"]
    assert len(result["stdout"]) <= 4000 < result["stdout_chars"]
    tab = terminal.generate_terminal_interface(
        {"_last_command": "pytest", "_last_stdout": result["stdout"]})
    assert "FAILED test_x: the reason" in tab


def test_a_command_out_of_time_still_shows_what_it_printed(tmp_path):
    started = time.monotonic()
    result = _run(
        tmp_path,
        "import time\nprint('got this far', flush=True)\ntime.sleep(60)\n", timeout_ms=3000,
    )
    assert result["timed_out"] is True and result["success"] is False
    assert "got this far" in result["stdout"]
    assert time.monotonic() - started < 20


def test_endless_output_is_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(terminal, "_MAX_DRAIN_CHARS", 200_000)
    result = _run(tmp_path, "while True: print('y' * 99)\n")
    assert "timed_out" not in result
    assert "the command was stopped" in result["stdout"]
    assert len(result["stdout"]) <= 4000


@pytest.mark.parametrize("size", [1, 5, 60, 4000])
def test_kept_text_never_exceeds_its_size(size):
    ends = terminal._Ends(size)
    for chunk in ("ab" * 3000, "c", "", "de" * 50):
        ends.add(chunk)
    assert len(ends.text()) <= size
    assert ends.total == 6101 and ends.truncated
    short = terminal._Ends(size)
    short.add("x")
    assert short.text() == "x" and not short.truncated
