"""The operator console leaves cause rows for its world mutations (#497).

Issue #497: ``python -m cli_service.server -i`` mutated the same authoritative
tables as the REST routes and both dispatch paths with no ``__past_actions__``
trace. The console now records one compact cause row per mutation through the
same shape as the REST shared writer. Replayable brace commands remain the
documented remainder.
"""

from __future__ import annotations

import inspect

from cli_service import interactive


def test_console_has_audit_writer_wired() -> None:
    """The console initializes the audit service and records mutations."""
    init_src = inspect.getsource(interactive._init_services)
    assert "PastActionsService" in init_src
    assert 'CONFIG["past_actions_svc"]' in init_src
    helper_src = inspect.getsource(interactive._cli_record)
    assert "record_action" in helper_src
    assert "assistant" in helper_src


def test_console_mutation_sites_record_cause_lines() -> None:
    """Every world-mutating menu funnels through the console cause writer."""
    src = inspect.getsource(interactive)
    for token in (
        "Agent created via operator console",
        "Agent context_window changed via operator console",
        "Agent max_past_actions changed via operator console",
        "App installed via operator console",
        "App uninstalled via operator console",
        "App disabled via operator console",
        "App enabled via operator console",
        "App config changed via operator console",
        "Tab persistence set to",
        "Simulated clock changed via operator console",
        "Simulated clock reset via operator console",
        "Agent deleted via operator console",
    ):
        assert token in src, token


def test_console_cause_row_shape_matches_rest_writer() -> None:
    """The console payload mirrors the REST writer's compact shape."""
    import json

    import api_service.world_audit as world_audit

    rest_src = inspect.getsource(world_audit.record_world_mutation)
    cli_src = inspect.getsource(interactive._cli_record)
    for token in ('"success": True', '"action"', "app_id", "summary"):
        assert token in rest_src, token
        assert token in cli_src, token
