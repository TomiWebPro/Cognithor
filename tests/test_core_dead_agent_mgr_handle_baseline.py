"""A dead, app-specific ``agent_mgr`` handle is absent from the handler context (#481).

Issue #481 describes an unauthorised frozen-core edit that added an untyped
``agent_mgr: Optional[object]`` parameter to ``AppHandlerContext.__init__``,
named for a nonexistent ``creator_mode`` app and promising "world_* delegates"
that do not exist. The sanctioned surface is ``agent_app_mgr`` plus
``get_app_config()`` / ``list_open_tabs()`` / ``app_store()``; the only
production construction site passes just the two real handles, so the extra
handle would always be ``None`` in both dispatch paths.

KNOWN BASELINE (agent.md rule 1: observe, don't assert wording): pin the exact
two-parameter constructor, the absence of any ``agent_mgr`` / ``creator_mode`` /
``world_*`` reference in core, the absence of the app anywhere on disk, and a
real handler context built by ``scan_app_handlers`` that carries no dead handle.
Landing the forbidden hunk (or the app) flips these pins. No core edits, no
issue status flips.
"""

from __future__ import annotations

import ast
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, make_services, stop_services

APP_MANAGER = ROOT / "core" / "app" / "app_manager.py"
PRODUCTION_ROOTS = ("core", "sim_agent_service", "api_service", "cli_service", "apps")
SANCTIONED_KWARGS = {"agent_app_mgr", "app_tab_mgr"}
APP = "answer"


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _class_def(tree: ast.AST, name: str) -> ast.ClassDef:
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    raise AssertionError(f"no class {name}")


def _init_of(cls: ast.ClassDef) -> ast.FunctionDef:
    for node in cls.body:
        if isinstance(node, ast.FunctionDef) and node.name == "__init__":
            return node
    raise AssertionError("no __init__")


def test_handler_context_constructor_has_only_the_two_sanctioned_handles_known_baseline() -> None:
    """KNOWN BASELINE (#481): exactly agent_app_mgr + app_tab_mgr, no agent_mgr."""
    cls = _class_def(ast.parse(_src(APP_MANAGER)), "AppHandlerContext")
    init = _init_of(cls)
    args = [a.arg for a in init.args.args]
    assert args == ["self", "agent_app_mgr", "app_tab_mgr"], args

    assigned = {
        node.attr
        for node in ast.walk(init)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and isinstance(node.ctx, ast.Store)
    }
    assert assigned == {"_agent_app_mgr", "_app_tab_mgr"}, assigned
    assert "_agent_mgr" not in assigned


def test_no_dead_handle_or_creator_mode_reference_in_core_known_baseline() -> None:
    """KNOWN BASELINE (#481): no agent_mgr / creator_mode / world_* in core."""
    src = _src(APP_MANAGER)
    for needle in ("_agent_mgr", "creator_mode", "world_"):
        assert needle not in src, needle

    # The app the dead handle was named after does not exist anywhere on disk.
    hit_dirs = [p for p in (ROOT / "apps").glob("*creator_mode*")]
    assert hit_dirs == [], hit_dirs
    for sub in ("proposals", "queues"):
        hits = [
            str(p.relative_to(ROOT))
            for p in (ROOT / sub).rglob("*")
            if "creator_mode" in p.name
        ]
        assert hits == [], hits


def test_every_production_context_build_uses_only_sanctioned_handles_known_baseline() -> None:
    """KNOWN BASELINE (#481): no production caller passes the dead keyword."""
    calls: list[dict] = []
    for sub in PRODUCTION_ROOTS:
        for path in (ROOT / sub).rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            for node in ast.walk(ast.parse(_src(path))):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = (
                    func.attr if isinstance(func, ast.Attribute)
                    else func.id if isinstance(func, ast.Name)
                    else None
                )
                if name == "AppHandlerContext":
                    calls.append({
                        "path": str(path.relative_to(ROOT)),
                        "kwargs": [kw.arg for kw in node.keywords],
                        "positional": len(node.args),
                    })
    assert calls, "expected at least the scan_app_handlers construction"
    for call in calls:
        assert set(call["kwargs"]).issubset(SANCTIONED_KWARGS), call
        assert "agent_mgr" not in call["kwargs"], call
        assert call["positional"] == 0, call


def test_sanctioned_accessors_still_cover_app_state_known_baseline() -> None:
    """KNOWN BASELINE (#481): the real delegates exist, so no second handle is needed."""
    cls = _class_def(ast.parse(_src(APP_MANAGER)), "AppHandlerContext")
    methods = {
        node.name for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for name in ("get_app_config", "list_open_tabs", "app_store"):
        assert name in methods, name


def test_live_handler_context_carries_no_dead_handle_known_baseline() -> None:
    """KNOWN BASELINE (#481): observe a context built by scan_app_handlers.

    A human driving the simulator reaches handlers through this context. It
    exposes the real ``_agent_app_mgr`` and the sanctioned delegates, but no
    ``_agent_mgr`` — so nothing about a "creator_mode" world control can be
    stepped through in the agent world.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _agent_id = make_services(Path(tmp))
        try:
            handler = services["app_tab_mgr"]._handlers[APP]
            ctx = handler.ctx
            assert type(ctx).__name__ == "AppHandlerContext"
            assert hasattr(ctx, "_agent_app_mgr")
            assert ctx._agent_app_mgr is services["agent_app_mgr"]
            assert not hasattr(ctx, "_agent_mgr")
            for name in ("get_app_config", "list_open_tabs", "app_store"):
                assert callable(getattr(ctx, name)), name
        finally:
            stop_services(services)
