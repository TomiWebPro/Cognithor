"""The handler context exposes exactly three sanctioned service handles (#481).

``AppHandlerContext`` deliberately carries three typed/known handles:

* ``agent_app_mgr`` — per-agent app install/config state,
* ``app_tab_mgr`` — the authoritative tab read path (issue #163),
* ``agent_mgr`` — the world-control handle used by the ``agent_mgr`` app.

Issue #481 pinned the older two-handle surface while that third handle was an
untyped dead parameter. The handle is now a sanctioned part of the context, so
these invariants assert the *exact* three-handle surface: the constructor takes
those three names (plus ``self``), assigns exactly their private attributes,
production construction sites may pass only those keywords, and a live context
built by ``scan_app_handlers`` carries no fourth manager handle. Extra handles
are still a regression.
"""

from __future__ import annotations

import ast
import tempfile
from pathlib import Path

from app_check import ROOT, make_services, stop_services

APP_MANAGER = ROOT / "core" / "app" / "app_manager.py"
PRODUCTION_ROOTS = ("core", "sim_agent_service", "api_service", "cli_service", "apps")
SANCTIONED_KWARGS = {"agent_app_mgr", "app_tab_mgr", "agent_mgr"}
SANCTIONED_ATTRS = {"_agent_app_mgr", "_app_tab_mgr", "_agent_mgr"}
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


def test_handler_context_constructor_has_exactly_the_three_sanctioned_handles() -> None:
    """Exactly agent_app_mgr + app_tab_mgr + agent_mgr; no fourth handle."""
    cls = _class_def(ast.parse(_src(APP_MANAGER)), "AppHandlerContext")
    init = _init_of(cls)
    args = [a.arg for a in init.args.args]
    assert args == ["self", "agent_app_mgr", "app_tab_mgr", "agent_mgr"], args

    assigned = {
        node.attr
        for node in ast.walk(init)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and isinstance(node.ctx, ast.Store)
    }
    assert assigned == SANCTIONED_ATTRS, assigned


def test_no_unauthorized_manager_handle_is_assigned_in_the_constructor() -> None:
    """Any additional ``self._*_mgr`` assignment is a regression."""
    cls = _class_def(ast.parse(_src(APP_MANAGER)), "AppHandlerContext")
    assigned = {
        node.attr
        for node in ast.walk(_init_of(cls))
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
        and isinstance(node.ctx, ast.Store)
    }
    extra = {name for name in assigned if name.endswith("_mgr")} - SANCTIONED_ATTRS
    assert extra == set(), extra


def test_every_production_context_build_uses_only_sanctioned_handles() -> None:
    """No production caller passes an unsanctioned keyword."""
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
        assert call["positional"] == 0, call


def test_sanctioned_accessors_still_cover_app_state() -> None:
    """The real delegates exist, so state never needs a fourth raw handle."""
    cls = _class_def(ast.parse(_src(APP_MANAGER)), "AppHandlerContext")
    methods = {
        node.name for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for name in ("get_app_config", "list_open_tabs", "app_store"):
        assert name in methods, name


def test_live_handler_context_carries_the_three_sanctioned_handles() -> None:
    """Observe a context built by scan_app_handlers through the simulator path.

    It exposes the three sanctioned handles and their delegates, but no fourth
    ``_*_mgr`` handle. The world-control handle is ``None`` for this unit
    construction (no full agent stack), which is the documented contract.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _agent_id = make_services(Path(tmp))
        try:
            handler = services["app_tab_mgr"]._handlers[APP]
            ctx = handler.ctx
            assert type(ctx).__name__ == "AppHandlerContext"
            assert ctx._agent_app_mgr is services["agent_app_mgr"]
            assert ctx._app_tab_mgr is services["app_tab_mgr"]
            assert hasattr(ctx, "_agent_mgr")
            assert ctx._agent_mgr is None
            manager_attrs = {k for k in vars(ctx) if k.endswith("_mgr")}
            assert manager_attrs == SANCTIONED_ATTRS, manager_attrs
            for name in ("get_app_config", "list_open_tabs", "app_store"):
                assert callable(getattr(ctx, name)), name
        finally:
            stop_services(services)
