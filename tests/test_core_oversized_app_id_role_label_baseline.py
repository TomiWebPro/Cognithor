"""A model-controlled `app_id` is stored raw and appended uncapped to the role label (#316).

Both dispatch paths take ``app_id = cmd.get("app_id", "")`` with no length or
type guard and pass it verbatim into ``record_action`` on the not-installed /
no-handler branches (``core/agent/runner.py:821-867`` and
``sim_agent_service/simulator.py:602-645``). ``__past_actions__`` caps the
action's ``display`` to 100 chars *first*, then appends ``[<app_id>]`` to the
role label *after* the cap (``core/past_action/past_actions.py:215-219``). A
50 KB ``app_id`` therefore returns a small error yet poisons every later
context rebuild with a 50 KB role-label suffix.

Observation smokes: drive the oversized ``app_id`` through the real simulator
``_dispatch`` and the real ``AgentRunner._do_execute``, READ the rendered
``__past_actions__`` tab on both paths, and probe the renderer's ordering.
Pinned as a KNOWN BASELINE so a shared ingestion cap flips these into bounded,
byte-identical labels. No timestamps, tab ids or wording snapshots beyond the
role label itself.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

RUNNER = ROOT / "core" / "agent" / "runner.py"
SIM = ROOT / "sim_agent_service" / "simulator.py"
RENDERER = ROOT / "core" / "past_action" / "past_actions.py"
BIG = "A" * 5000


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _assistant_rows(services, aid):
    return [r for r in services["past_actions_svc"].get_recent_actions(aid, 50)
            if r.role == "assistant"]


def _role_lines(rendered):
    return [ln for ln in rendered.splitlines() if "HARNESS [" in ln]


def test_simulator_caps_oversized_app_id_at_ingestion_fix():
    """FIXED (#316): sim's not-installed branch stores a bounded app_id."""
    from core.agent.command_input import APP_ID_MAX_CHARS

    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="big-app-id-sim").agent_id
            results = dispatch(services, aid, {
                "command": "execute", "app_id": BIG, "action": {},
            })
            errors = [r for r in results if r.get("type") == "error"]
            assert errors and "not installed" in errors[0]["data"]["error"]

            rows = _assistant_rows(services, aid)
            assert len(rows) == 1
            assert len(rows[0].app_id) == APP_ID_MAX_CHARS  # capped

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert BIG not in rendered
            assert len(_role_lines(rendered)[0]) < 500
        finally:
            stop_services(services)


def test_runner_caps_oversized_app_id_at_ingestion_fix():
    """FIXED (#316): production _do_execute stores the same bounded value."""
    from core.agent.command_input import APP_ID_MAX_CHARS

    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="big-app-id-run").agent_id
            _label, err = _runner(services)._do_execute({"app_id": BIG, "action": {}}, aid)
            assert "not installed" in err["error"]

            rows = _assistant_rows(services, aid)
            assert len(rows) == 1
            assert len(rows[0].app_id) == APP_ID_MAX_CHARS

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert BIG not in rendered
        finally:
            stop_services(services)


def test_both_paths_render_identical_bounded_role_label_fix():
    """FIXED (#316): both paths cap identically and collapse into one (x2) line."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="big-app-id-parity").agent_id
            dispatch(services, aid, {
                "command": "execute", "app_id": BIG, "action": {},
            })
            _runner(services)._do_execute({"app_id": BIG, "action": {}}, aid)

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            lines = _role_lines(rendered)
            # Identical role labels collapse into a single (x2) line (#199),
            # which itself proves the two paths rendered byte-identically.
            assert len(lines) == 1
            assert lines[0].endswith("(x2)")
            assert BIG not in lines[0]
            assert len(lines[0]) < 500          # the role label is bounded
        finally:
            stop_services(services)


def test_renderer_bounds_display_and_app_id_fix():
    """FIXED (#316): the display cap uses the shared constant and app ids are capped."""
    src = RENDERER.read_text(encoding="utf-8")
    assert "limit = max_display_chars()" in src
    assert "if len(display) > limit:" in src
    assert src.index("if len(display) > limit:") < src.index('if a["app_id"]:')
    # Both ingestion paths route the model-controlled id through the shared cap.
    for path in (RUNNER, SIM):
        text = path.read_text(encoding="utf-8")
        assert "coerce_app_id" in text or "APP_ID_MAX_CHARS" in text


def test_control_short_app_id_renders_a_bounded_label():
    """Control (#316): a normal app id still yields a compact role label."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="short-app-id-control").agent_id
            _runner(services)._do_execute(
                {"app_id": "list_directory", "action": {}}, aid)
            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            lines = _role_lines(rendered)
            assert len(lines) == 1
            assert "HARNESS [list_directory]:" in lines[0]
            assert len(lines[0]) < 500
        finally:
            stop_services(services)
