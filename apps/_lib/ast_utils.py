"""Shared AST symbol-enumeration helper for code-inspection apps.

Owns the ``tree.body`` walk, class/method dotted-qualname construction,
private-name filtering, ``__all__`` handling, dedupe and the symbol cap.
Each app keeps its own row shape via ``sig_fn`` and its own result assembly.
"""
from __future__ import annotations

import ast
from typing import AbstractSet, Any, Callable, Optional


def collect_symbols(tree: ast.AST, *, include_private: bool = False,
                    max_symbols: int = 500,
                    respect_all: bool = False,
                    sig_fn: Optional[Callable[[ast.AST], Any]] = None,
                    include_constants: bool = False,
                    leaf_visibility: bool = False,
                    exclude: AbstractSet[str] = frozenset(),
                    budget: Optional[int] = None,
                    ) -> tuple[list[dict], bool]:
    """Enumerate top-level functions/classes/methods as dotted qualnames.

    Returns ``(symbols, truncated)`` where each symbol is
    ``{"name": qualname, "kind": "function"|"class"|"method"|"constant",
    "line": lineno, "sig": ...}``. ``exclude`` skips already-known names
    (multi-file accumulation); ``budget`` caps only newly added symbols
    (defaults to ``max_symbols``).
    """
    allowed: Optional[set[str]] = None
    if respect_all:
        try:
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for t in node.targets:
                        if isinstance(t, ast.Name) and t.id == "__all__":
                            val = node.value
                            if isinstance(val, (ast.List, ast.Tuple)):
                                names = []
                                for e in val.elts:
                                    if isinstance(e, ast.Constant) and isinstance(e.value, str):
                                        names.append(e.value)
                                allowed = set(names)
        except Exception:
            allowed = None

    def visible(name: str) -> bool:
        if not name:
            return False
        check = name.split(".")[-1] if leaf_visibility else name
        if allowed is not None and check not in allowed:
            return False
        if not include_private and check.startswith("_"):
            return False
        return True

    limit = max_symbols if budget is None else budget
    symbols: list[dict] = []
    seen: set[str] = set()
    truncated = False

    def add(name: str, kind: str, node: Any) -> None:
        nonlocal truncated
        if not visible(name) or name in seen or name in exclude:
            return
        if len(symbols) >= limit:
            truncated = True
            return
        seen.add(name)
        sig = sig_fn(node) if (sig_fn is not None and node is not None) else None
        line = getattr(node, "lineno", 0) if node is not None else 0
        symbols.append({"name": name, "kind": kind, "line": line, "sig": sig})

    body = getattr(tree, "body", []) or []
    for child in body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(child.name, "function", child)
        elif isinstance(child, ast.ClassDef):
            add(child.name, "class", child)
            for member in getattr(child, "body", []) or []:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(f"{child.name}.{member.name}", "method", member)
        elif include_constants and isinstance(child, ast.Assign):
            for target in child.targets:
                if isinstance(target, ast.Name):
                    add(target.id, "constant", None)
        elif include_constants and isinstance(child, ast.AnnAssign) and isinstance(
                child.target, ast.Name):
            add(child.target.id, "constant", None)
    return symbols, truncated
