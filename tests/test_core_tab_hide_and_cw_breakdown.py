"""Operator screen cleanup: hide/unhide tabs + itemised Context Window meter.

Design rule (screen analogy): the agent is the operator — it decides what
is on its screen. Hiding a tab is reversible operator cleanup (the tab
stays stored; unhide restores it), and the Context Window tab itemises
per-tab usage so the operator can choose what to clean up instead of the
harness compacting the largest tab automatically.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.context_window.handler import ContextWindowHandler


def test_cw_breakdown_renders_largest_first_and_tolerates_garbage() -> None:
    handler = ContextWindowHandler()
    text = handler.generate_interface({
        "used_tokens": 1000,
        "max_tokens": 100000,
        "tab_breakdown": [
            {"tab_id": "t2", "app_id": "read_from_file", "tab_label": "b.txt", "tokens": 100},
            {"tab_id": "t1", "app_id": "__past_actions__", "tab_label": None, "tokens": 700},
            "garbage",
            {"tab_id": "t3", "app_id": "read_from_file", "tab_label": "a.txt", "tokens": "x"},
        ],
        "hidden_tab_count": 2,
    })
    assert "Tokens: 1,000 / 100,000" in text
    assert "Tab usage (largest first" in text
    # Largest first regardless of input order.
    assert text.index("__past_actions__") < text.index("(b.txt)")
    assert "id=t1" in text and "~700 tok" in text
    assert "Hidden by you: 2 tabs" in text

    # Forged params (issue #257 shape) must never crash the render.
    for junk in (None, "x", 42, [{"nope": 1}]):
        rendered = handler.generate_interface({
            "used_tokens": "abc", "max_tokens": None, "tab_breakdown": junk,
        })
        assert "[Context Window]" in rendered


def _context(services, agent_id) -> str:
    results = dispatch(services, agent_id, {"command": "context"})
    contexts = [r for r in results if r.get("type") == "context"]
    assert contexts, results
    return contexts[-1]["content"]


def _read_tab(services, agent_id, label):
    for tab in services["app_tab_mgr"].list_open_apps(agent_id):
        if tab.app_id == "read_from_file" and tab.tab_label == label:
            return tab
    raise AssertionError(f"no read tab labelled {label!r}")


def test_hide_unhide_roundtrip_and_cw_breakdown() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "a.txt").write_text("Alpha-111\n", encoding="utf-8")
        (tmp / "b.txt").write_text("Bravo-222\n", encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            for name in ("a.txt", "b.txt"):
                executed = result_of(dispatch(services, agent_id, {
                    "command": "execute", "app_id": "read_from_file",
                    "action": {"filePath": str(tmp / name)},
                }), "execute")
                assert executed["success"] is True

            # The meter itemises both tabs with their ids.
            world = _context(services, agent_id)
            assert "Tab usage (largest first" in world, world[-2000:]
            assert "(a.txt)" in world and "(b.txt)" in world
            assert "Alpha-111" in world and "Bravo-222" in world

            b_tab = _read_tab(services, agent_id, "b.txt")
            hidden = result_of(dispatch(services, agent_id, {
                "command": "hide", "tab_id": b_tab.id,
            }), "hide")
            assert hidden == {"tab_id": b_tab.id, "status": "hidden"}

            # Hidden: its tab section is off the screen, named in the
            # restore marker. (A one-line past-action summary preview of
            # the read may remain in History; the tab body is what hide
            # controls.)
            world = _context(services, agent_id)
            assert "Alpha-111" in world
            tab_sections = [s for s in world.split("[tab ") if s.startswith("] [")]
            assert not any(
                "[read_from_file] (b.txt)" in s.splitlines()[0] for s in tab_sections
            ), world
            assert "tabs hidden by you" in world
            assert f"id={b_tab.id}" in world
            assert "Hidden by you: 1 tabs" in world

            # The tabs listing flags it hidden.
            tabs = result_of(dispatch(services, agent_id, {"command": "tabs"}), "tabs")
            entry = next(t for t in tabs if t["tab_id"] == b_tab.id)
            assert entry["is_hidden"] is True

            # Unhide via the alias form restores the exact tab.
            restored = result_of(dispatch(services, agent_id, {
                "command": "unhide_tab", "tab_id": b_tab.id,
            }), "unhide")
            assert restored == {"tab_id": b_tab.id, "status": "visible"}
            world = _context(services, agent_id)
            assert "Bravo-222" in world
            assert "tabs hidden by you" not in world
        finally:
            stop_services(services)


def test_hide_is_agent_scoped_and_missing_tab_errors() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "a.txt").write_text("Alpha-111\n", encoding="utf-8")
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "read_from_file")
            result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": "read_from_file",
                "action": {"filePath": str(tmp / "a.txt")},
            }), "execute")
            tab = _read_tab(services, agent_id, "a.txt")
            other = services["agent_mgr"].create_agent(name="someone-else")
            mgr = services["app_tab_mgr"]
            assert mgr.set_tab_hidden(tab.id, True, agent_id=other.agent_id) is False
            assert mgr.set_tab_hidden("no-such-tab", True, agent_id=agent_id) is False
            assert mgr.set_tab_hidden(tab.id, True, agent_id=agent_id) is True
            assert mgr.get_open_app(tab.id, agent_id).is_hidden is True

            missing = result_of(dispatch(services, agent_id, {
                "command": "hide", "tab_id": "no-such-tab",
            }), "hide")
            assert "error" in missing["data"] if "data" in missing else "error" in str(missing)
        finally:
            stop_services(services)
