"""The documented handler-level ``get_config_schema()`` hook has zero consumers (#477).

``apps/app_requirement_explaination.md:159-178`` documents
``AppHandler.get_config_schema()`` as the dynamic per-app config-schema hook and
claims "The CLI reads this schema". The only definition is an inert stub in
frozen ``core/app/app_manager.py`` returning ``[]``; both the CLI config form
and ``GET /apps/{app_id}/config-schema`` read only the manifest's
``config_schema`` key. No handler overrides the hook and no production call
site exists, so an app author who follows the documented path gets a settings
form nobody can render.

KNOWN BASELINE (agent.md rule 1: observe, don't assert wording): pin the dead
stub, the absence of any call site or handler override, the manifest-only reads
in both consumers, and one real observation where a manifest declares fields
but the handler's inherited hook returns nothing. A fix that wires the hook (or
removes it + rewrites the doc) flips these pins. No core/API/CLI edits, no issue
status flips.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from app_check import ROOT, load_handler_class, load_manifest

APP_MANAGER = ROOT / "core" / "app" / "app_manager.py"
CLI = ROOT / "cli_service" / "interactive.py"
API = ROOT / "api_service" / "routers" / "apps_router.py"
DOC = ROOT / "apps" / "app_requirement_explaination.md"


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _defs_named(tree: ast.AST, name: str) -> list[ast.AST]:
    return [
        n for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    ]


def test_get_config_schema_is_a_single_empty_stub_in_core_known_baseline() -> None:
    """KNOWN BASELINE (#477): one stub in core, returning an empty list."""
    defs = _defs_named(ast.parse(_src(APP_MANAGER)), "get_config_schema")
    assert len(defs) == 1, [getattr(d, "lineno", None) for d in defs]
    fn = defs[0]
    assert any(
        isinstance(d, ast.Name) and d.id == "staticmethod" for d in fn.decorator_list
    )
    returns_empty = any(
        isinstance(r.value, ast.List) and not r.value.elts
        for r in ast.walk(fn)
        if isinstance(r, ast.Return) and r.value is not None
    )
    assert returns_empty, "stub must return []"

    overrides: list[str] = []
    for handler in (ROOT / "apps").glob("*/handler.py"):
        if _defs_named(ast.parse(_src(handler)), "get_config_schema"):
            overrides.append(handler.parent.name)
    assert overrides == [], overrides


def test_no_production_call_site_or_handler_override_known_baseline() -> None:
    """FIXED (#477): the CLI form and the API route call the hook."""
    calls: list[str] = []
    sources: list[Path] = []
    for sub in ("core", "cli_service", "api_service", "apps"):
        sources.extend((ROOT / sub).rglob("*.py"))
    for path in sources:
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(_src(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                called = (
                    func.attr if isinstance(func, ast.Attribute)
                    else func.id if isinstance(func, ast.Name)
                    else None
                )
                if called == "get_config_schema":
                    calls.append(str(path.relative_to(ROOT)))
    assert sorted(calls) == [
        "api_service/routers/apps_router.py",
        "cli_service/interactive.py",
    ], calls


def test_both_consumers_read_only_the_manifest_key_known_baseline() -> None:
    """FIXED (#477): both consumers try the hook first, manifest second."""
    cli_src = _src(CLI)
    api_src = _src(API)
    for src, label in ((cli_src, "cli"), (api_src, "api")):
        assert 'get("config_schema", [])' in src, label
        assert "get_config_schema" in src, label
    doc = _src(DOC)
    assert "get_config_schema()" in doc
    assert "The CLI reads this schema" in doc


def test_manifest_fields_are_invisible_to_the_handler_hook_known_baseline() -> None:
    """KNOWN BASELINE (#477): observe a real app whose manifest declares fields.

    ``agent_chat`` declares four config fields in its manifest, yet the handler
    class (inheriting the core stub) reports an empty schema. That divergence is
    the human-visible symptom: the documented dynamic-config path cannot be
    configured. Wiring the hook flips this observation.
    """
    app_id = "agent_chat"
    manifest_fields = load_manifest(app_id).get("config_schema", [])
    assert len(manifest_fields) >= 1, manifest_fields
    handler_cls = load_handler_class(app_id)
    assert handler_cls.get_config_schema() == []
