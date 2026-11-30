"""Simulator ``apps`` observation advertises the global registry (#490).

``sim_agent_service/simulator.py``'s ``apps`` branch calls
``app_registry.list_available_apps()`` — the global ``apps`` table — while both
the agent's own ``[Available Apps]`` tab (``core/app/list_apps.py``) and the
simulator's execute gate use
``agent_app_mgr.list_enabled_agent_apps(agent_id)``. Both surfaces are labelled
"Available Apps", so a human rehearsing sees a capability set that is a strict
superset of the one the agent can actually use: almost any listed app fails on
execute. This is not #247 (the *waste* of persisting the payload into past
actions) — it is the wrong catalog, observed on the human-simulation path.

These are KNOWN BASELINE observation smokes (agent.md rule 1: observe, don't
assert wording): pin the data source and label structurally, then observe one
superset observation and one failed execute of an unlisted app. No code under
``sim_agent_service`` / ``core`` is edited and no issue Status is flipped. A fix
that sources the observation from the agent's enabled set (or explicitly keys
both catalogs) flips these pins.
"""

from __future__ import annotations

import inspect
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, dispatch, install_app, make_services, result_of, stop_services
import sim_agent_service.simulator as simulator
from log_service import DbLogHandler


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


MARKER = "[Available Apps]"


def _context_content(results: list[dict]) -> str:
    for r in results:
        if r.get("type") == "context" and isinstance(r.get("content"), str):
            return r["content"]
    raise AssertionError(f"no context observation in {results!r}")


def _available_apps_section(content: str) -> str:
    """Only the ``[Available Apps]`` tab body — not the past-action JSON echo."""
    lines = content.splitlines()
    for i, line in enumerate(lines):
        if MARKER in line:
            out = []
            for following in lines[i + 1:]:
                if following.startswith("[tab "):
                    break
                out.append(following)
            return "\n".join(out)
    raise AssertionError(f"no {MARKER!r} tab in the rebuilt context")


def test_apps_observation_reads_the_global_registry_known_baseline() -> None:
    """KNOWN BASELINE (#490): the branch uses list_available_apps, not enabled."""
    src = inspect.getsource(simulator._dispatch)
    i = src.index('command in ("apps",)')
    branch = src[i:i + 450]
    assert "list_available_apps()" in branch
    assert "list_enabled_agent_apps" not in branch

    help_line = next(
        line for line in src.splitlines() if '"apps": {' in line
    )
    assert "List available apps" in help_line  # same label as the tab

    apps_py = (Path(ROOT) / "core" / "app" / "list_apps.py").read_text(encoding="utf-8")
    assert "list_enabled_agent_apps" in apps_py  # the tab's authoritative source


def test_apps_observation_is_a_superset_of_the_enabled_tab_known_baseline() -> None:
    """KNOWN BASELINE (#490): a global-only app is listed but cannot execute."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "list_directory")  # the only enabled app

            observed = result_of(dispatch(services, aid, {"command": "apps"}), "apps")
            ids = {a["app_id"] for a in observed}
            assert "list_directory" in ids
            assert "web_search" in ids  # global, but not installed for this agent
            assert len(observed) > 1  # a strict superset of the one enabled app

            section = _available_apps_section(
                _context_content(dispatch(services, aid, {"command": "context"}))
            )
            assert 'open_app:"list_directory"' in section
            assert 'open_app:"web_search"' not in section  # tab disagrees with observation

            errors = [
                r for r in dispatch(services, aid, {
                    "command": "execute", "app_id": "web_search", "action": {},
                })
                if r.get("type") == "error"
            ]
            assert errors
            assert "not installed or not enabled" in json.dumps(errors[0]["data"])
        finally:
            stop_services(services)
