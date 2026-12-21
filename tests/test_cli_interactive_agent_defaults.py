"""The operator console's first-agent defaults must be usable out of the box.

Q20 F3: creating an agent from the TUI used the historical API defaults
(4096 context / 15 past actions) - the console itself then warned
"context window is 4096 - too small for complex tasks" and "no apps
configured". The human onboarding path now starts from research-backed values.
"""
from __future__ import annotations

import inspect

from cli_service import interactive


def test_first_agent_defaults_are_usable() -> None:
    assert interactive.CREATE_AGENT_DEFAULT_CONTEXT_WINDOW >= 128_000
    assert interactive.CREATE_AGENT_DEFAULT_MAX_PAST_ACTIONS >= 128


def test_create_agent_prompts_use_the_constants() -> None:
    src = inspect.getsource(interactive)
    assert "default=str(CREATE_AGENT_DEFAULT_CONTEXT_WINDOW)" in src
    assert "default=str(CREATE_AGENT_DEFAULT_MAX_PAST_ACTIONS)" in src
    # the historical hard-coded defaults are gone from the console
    assert 'default="4096"' not in src
    assert 'default="15"' not in src
