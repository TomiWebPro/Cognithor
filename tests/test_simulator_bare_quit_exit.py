"""Bare `quit`/`exit` leaves the simulator (README step 5's documented way out).

Before this fix a bare word was not JSON, so it fell through to the
"Nothing matched" branch and re-rendered the world instead of leaving - only
Ctrl+D (EOF) or the JSON `{"command": "quit"}` form exited. The helper below
is what `simulation_main`'s input loop consults; the JSON forms still go
through the dispatcher unchanged.
"""

from __future__ import annotations

import pytest

from sim_agent_service.simulator import is_bare_quit


@pytest.mark.parametrize("raw", ["quit", "exit", "QUIT", "Exit", "  quit  "])
def test_bare_quit_words_leave(raw: str) -> None:
    assert is_bare_quit(raw) is True


@pytest.mark.parametrize("raw", ["", "quitting", "quit notes", "help",
                                 '{"command": "quit"}', "context"])
def test_other_input_does_not_leave(raw: str) -> None:
    assert is_bare_quit(raw) is False
