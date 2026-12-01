"""AST module symbol enumeration is reimplemented in 5 code-inspection apps (#478).

VISION.md:34-36 names "missing shared helpers in ``apps/_lib/`` that N apps
reimplement" as the leverage lens. Five handlers independently walk an ``ast``
tree for top-level funcs/classes, dotted ``Class.method`` qualnames, a private
name filter and a symbol cap with a ``truncated`` flag. ``apps/_lib/`` owns only
``fs.py`` / ``interface.py`` / ``output.py`` / ``path_guard.py`` — no AST helper.
The copies have already drifted: ``api_diff`` uses ``public_only``,
``test_coverage_map`` and ``code_scan`` use ``include_private``, ``code_outline``
uses neither, and ``repo_map`` emits flat lists with no dotted names.

KNOWN BASELINE (agent.md rule 1: observe, don't assert wording): pin the absent
shared helper, each app's local walker, and the divergent visibility/qualname
contracts over the real handler sources. No app/core/_lib edits, no issue status
flips. Landing a shared helper and migrating the call sites flips these pins.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from app_check import ROOT

LIB = ROOT / "apps" / "_lib"

# The five handlers named in issues/478 and their local symbol-walker entry point.
WALKERS = {
    "api_diff": "_collect_file_surface",
    "code_outline": "_collect_symbols",
    "test_coverage_map": "_collect_symbols",
    "code_scan": "_functions",
    "repo_map": "_parse_module",
}

# Apps that build a dotted ``Class.method`` qualname locally (repo_map emits flat
# lists, so it is intentionally not in this group).
DOTTED_APPS = ("api_diff", "code_outline", "test_coverage_map", "code_scan")

DOTTED_FSTRING = re.compile(r'f"\{[^{}]+\}\.\{[^{}]+\}"')
DOTTED_JOIN = re.compile(r'"\."\.join\(')


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _handler(app_id: str) -> str:
    # Split apps keep walkers in modes_*/_shared; scan the dir.
    return "\n".join(
        _src(p) for p in sorted((ROOT / "apps" / app_id).glob("*.py"))
    )


def _lib_source() -> str:
    return "\n".join(_src(p) for p in LIB.glob("*.py"))


def test_no_shared_ast_symbol_helper_in_lib_known_baseline() -> None:
    """FIXED (#478, batch-e2): the shared helper landed as
    ``apps/_lib/ast_utils.py::collect_symbols``."""
    assert (LIB / "ast_utils.py").exists()
    src = _lib_source()
    assert "def collect_symbols(" in src


def test_each_named_handler_defines_its_own_symbol_walker_known_baseline() -> None:
    """KNOWN BASELINE (#478): all five apps still carry a local walker."""
    for app_id, fn_name in WALKERS.items():
        tree = ast.parse(_handler(app_id))
        found = [
            n for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and n.name == fn_name
        ]
        assert found, (app_id, fn_name)


def test_visibility_flag_contract_has_drifted_known_baseline() -> None:
    """FIXED (#478, batch-e2): ``api_diff`` now delegates to the shared helper
    (its own ``public_only`` entry contract is unchanged); the remaining
    handlers keep their local spellings.
    """
    api_diff = _handler("api_diff")
    coverage = _handler("test_coverage_map")
    scan = _handler("code_scan")
    outline = _handler("code_outline")
    assert "public_only" in api_diff
    assert "collect_symbols(" in api_diff
    assert "include_private" in coverage and "public_only" not in coverage
    assert "include_private" in scan and "public_only" not in scan
    assert "include_private" not in outline and "public_only" not in outline


def test_dotted_qualname_construction_is_local_and_inconsistent_known_baseline() -> None:
    """FIXED (#478, batch-e2): ``api_diff`` and ``test_coverage_map`` now
    delegate dotted-name construction to the shared helper; the remaining
    handlers keep their local spellings.
    """
    for app_id in ("code_outline", "code_scan"):
        src = _handler(app_id)
        assert DOTTED_FSTRING.search(src) or DOTTED_JOIN.search(src), app_id
    assert "collect_symbols(" in _handler("api_diff")
    assert "collect_symbols(" in _handler("test_coverage_map")
    # repo_map's walk emits flat def/class/import lists instead of dotted names.
    repo = _handler("repo_map")
    assert DOTTED_FSTRING.search(repo) is None
    assert "defs.append(" in repo and "classes.append(" in repo


def test_symbol_cap_enforcement_is_inconsistent_across_copies_known_baseline() -> None:
    """KNOWN BASELINE (#478): only some copies enforce a symbol cap locally.

    ``api_diff`` / ``code_outline`` / ``test_coverage_map`` carry a
    ``max_symbols`` (or ``sym_cap``) bound; ``code_scan`` and ``repo_map`` do
    not. The drift is the point — a shared helper with one cap contract
    collapses both groups and flips this observation.
    """
    capped = [
        app_id for app_id in WALKERS
        if "max_symbols" in _handler(app_id) or "sym_cap" in _handler(app_id)
    ]
    uncapped = [app_id for app_id in WALKERS if app_id not in capped]
    assert set(capped) == {"api_diff", "code_outline", "test_coverage_map"}, capped
    assert set(uncapped) == {"code_scan", "repo_map"}, uncapped
