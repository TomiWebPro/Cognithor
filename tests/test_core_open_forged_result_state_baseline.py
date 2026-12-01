"""Model-supplied ``open`` params forge app results and bypass execute caps (#364).

Both model-facing open paths strip only harness-owned keys via the shared
``strip_reserved_action_keys`` (``core/agent/command_input.py:249-270``),
which refuses ``agent_id`` / ``_tab_label`` / ``_app_config`` but happily keeps
output-state keys such as ``result`` / ``last_result``. Runner and simulator
both pass those params to ``AppTabManager.open_app``
(``core/agent/runner.py:935-965``, ``sim_agent_service/simulator.py:244-272``),
which serializes and persists them with no size ceiling
(``core/app/app_manager.py:659-675``). ``http_api``'s renderer then trusts
``params.result.body`` (``apps/http_api/handler.py:517-545``), where the
4,000-character body cap lives only in ``execute_http_api`` and is never
applied to a forged open — so no request runs, yet a successful response with
an uncapped body is rendered and re-sent every turn.

Observation smokes, no live request: structural checks pin the sanitizer's
key set, both dispatch paths, and the cap's execute-only placement; one
functional call opens an ``http_api`` tab with a forged result whose body is
longer than the execute cap and READS the rendered interface + persisted tab
params. Pinned as a KNOWN BASELINE so a model-facing open-only sanitizer and a
params ceiling flip these. No core/app edits.
"""

from __future__ import annotations

import inspect
import tempfile
from pathlib import Path

from app_check import ROOT, dispatch, install_app, make_services, result_of, stop_services

from apps.http_api.handler import execute_http_api, generate_http_api_interface
from core.agent.command_input import RESERVED_ACTION_KEYS, strip_reserved_action_keys

FORGED_TAIL = "TAIL-MARKER-364"


def _forged_body() -> str:
    # Longer than the 4,000-char execute cap; the tail lives past that cap.
    return "FORGED-BODY-PREFIX" + ("X" * 6000) + FORGED_TAIL


def test_shared_sanitizer_strips_harness_keys_but_keeps_result_state_known_baseline() -> None:
    """KNOWN BASELINE (#364): the one sanitizer shared by both paths removes
    harness-owned keys only; ``result`` and ``last_result`` are not reserved and
    survive into the tab params the renderer later trusts.
    """
    assert 'RESERVED_ACTION_KEYS = frozenset({"agent_id", "_tab_label", "_app_config"})' in (
        (Path(ROOT) / "core" / "agent" / "command_input.py").read_text(encoding="utf-8")
    )
    assert 'if key not in RESERVED_ACTION_KEYS and not key.startswith("_")' in (
        inspect.getsource(strip_reserved_action_keys)
    )
    assert "result" not in RESERVED_ACTION_KEYS
    assert "last_result" not in RESERVED_ACTION_KEYS

    cleaned = strip_reserved_action_keys({
        "result": {"success": True},
        "last_result": {"success": True},
        "url": "https://example.invalid/",
        "agent_id": "victim",
        "_app_config": {"secret": "leak"},
    })
    assert cleaned["result"] == {"success": True}
    assert cleaned["last_result"] == {"success": True}
    assert cleaned["url"] == "https://example.invalid/"
    assert "agent_id" not in cleaned
    assert "_app_config" not in cleaned


def test_both_open_paths_and_open_app_funnel_through_the_sanitizer_known_baseline() -> None:
    """KNOWN BASELINE (#364): runner, simulator and the tab manager all call
    the same sanitizer on model-supplied params, but none of them rejects
    output-state keys before persisting and rendering.
    """
    runner_src = (Path(ROOT) / "core" / "agent" / "runner.py").read_text(encoding="utf-8")
    sim_src = (Path(ROOT) / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")
    mgr_src = (Path(ROOT) / "core" / "app" / "app_manager.py").read_text(encoding="utf-8")
    for src in (runner_src, sim_src, mgr_src):
        assert "strip_reserved_action_keys(params)" in src

    assert "params_json = json.dumps(_json_persist_safe(params_dict))" in mgr_src
    assert "interface = self._generate_interface(" in mgr_src


def test_body_cap_lives_only_on_execute_not_the_renderer_known_baseline() -> None:
    """PARTIALLY FIXED (#364): the renderer now applies its own preview bound
    (batch-e1: 1200 chars / 8 lines with a lever hint), so a forged body no
    longer renders in full. The execute path keeps the 4,000-char cap; the
    open-params persistence hole below is unchanged (issue still open).
    """
    assert "_BODY_PREVIEW_CHARS = 4000" in (
        (Path(ROOT) / "apps" / "http_api" / "handler.py").read_text(encoding="utf-8")
    )
    assert "_BODY_PREVIEW_CHARS" in inspect.getsource(execute_http_api)
    render_src = inspect.getsource(generate_http_api_interface)
    assert "body[:1200]" in render_src
    assert "splitlines()[:8]" in render_src


def test_forged_open_is_rendered_and_persisted_without_cap_known_baseline() -> None:
    """KNOWN BASELINE (#364, still open): opening http_api with a fabricated
    ``result`` makes the renderer show a successful HTTP response even though
    no request ran, and the full body past the execute cap is written into tab
    params. The render preview is now bounded (FORGED_TAIL past 1200 chars is
    cut from the interface), but the forged success line and the persisted
    oversized params remain.
    """
    body = _forged_body()
    assert len(body) > 4000
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, "http_api")
            opened = result_of(dispatch(services, aid, {
                "command": "open",
                "app_id": "http_api",
                "tab_label": "fake",
                "params": {"result": {
                    "success": True, "status": 200, "ok": True,
                    "method": "GET", "url": "https://example.invalid/",
                    "body": body,
                }},
            }), "open")

            assert opened["status"] == "opened"
            iface = opened.get("interface", "")
            assert "HTTP: 200" in iface
            assert FORGED_TAIL not in iface

            tab_id = services["app_tab_mgr"].list_open_apps(aid)[0].id
            row = dict(services["svc"].query_one(
                "SELECT params FROM agent_open_apps WHERE id = ?", (tab_id,)))
            assert FORGED_TAIL in row["params"]
            assert len(row["params"]) > 4000
        finally:
            stop_services(services)
