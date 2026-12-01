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


def test_simulator_persists_oversized_app_id_verbatim_known_baseline():
    """KNOWN BASELINE (#316): sim's not-installed branch stores all 5000 chars."""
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
            stored = [r for r in rows if r.app_id == BIG]
            assert len(stored) == 1
            assert len(stored[0].app_id) == 5000  # raw, uncapped

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert BIG in rendered
        finally:
            stop_services(services)


def test_runner_persists_oversized_app_id_verbatim_known_baseline():
    """KNOWN BASELINE (#316): production _do_execute stores the same raw value."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name="big-app-id-run").agent_id
            _label, err = _runner(services)._do_execute({"app_id": BIG, "action": {}}, aid)
            assert "not installed" in err["error"]

            rows = _assistant_rows(services, aid)
            stored = [r for r in rows if r.app_id == BIG]
            assert len(stored) == 1
            assert len(stored[0].app_id) == 5000

            rendered = services["past_actions_svc"].generate_tab_interface(aid, 50)
            assert BIG in rendered
        finally:
            stop_services(services)


def test_both_paths_render_identical_unbounded_role_label_known_baseline():
    """KNOWN BASELINE (#316): the 50 KB suffix is byte-identical on both paths."""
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
            assert BIG in lines[0]
            assert len(lines[0]) > 5000          # the role label is the bloat
        finally:
            stop_services(services)


def test_renderer_caps_display_before_appending_app_id_known_baseline():
    """KNOWN BASELINE (#316): the 100-char cap precedes the app_id suffix."""
    src = RENDERER.read_text(encoding="utf-8")
    assert "if len(display) > 100:" in src
    assert "role_label = f\"{role_label} [{a.app_id}]\"" in src
    assert src.index("if len(display) > 100:") < src.index("if a.app_id:")
    # Neither ingestion path caps the value before record_action.
    for path in (RUNNER, SIM):
        text = path.read_text(encoding="utf-8")
        assert 'app_id = cmd.get("app_id", "")' in text or \
            'app_id = item.get("app_id", "")' in text
        assert "cap_app_id" not in text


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
