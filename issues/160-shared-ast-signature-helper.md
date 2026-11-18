# [P2] AST function-signature renderer duplicated in three code-scanning apps

- Status: open
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `apps/change_impact/handler.py:185`
  - `apps/error_path_audit/handler.py:224`
  - `apps/test_coverage_map/handler.py:223`
  - Near-variant: `apps/code_outline/handler.py:92`
  - `apps/_lib/` has no AST/signature helper

## Problem
Three code-scanning apps carry a byte-identical helper that renders a Python `ast.arguments` node into a capped function signature string:

```python
def _signature(node, max_chars: int) -> str:
    if node is None:
        return ""
    a = node.args
    parts = [arg.arg for arg in getattr(a, "posonlyargs", [])]
    parts += [arg.arg for arg in a.args]
    if a.vararg:
        parts.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        parts.append("*")
    parts += [arg.arg for arg in a.kwonlyargs]
    if a.kwarg:
        parts.append("**" + a.kwarg.arg)
    sig = "(" + ", ".join(parts) + ")"
    sig, _, _ = truncate_text(sig, max_chars=max_chars, marker="...")
    return sig
```

A fourth app (`code_outline:92`) has a near-variant without the `max_chars` cap. Signature formatting has subtle correctness details (posonly args, `*` separator, kwonly args, `**kwargs`) that should be maintained in one place, not three. No existing issue covers this: #141 files the glob magic/anchor helpers and #121 files generic `_cap`/`_norm` text helpers for these apps, but neither names an AST signature formatter. A grep confirms no `_signature` appears in any issue or proposal.

Do **not** fold in the unrelated `_signature` definitions in `claim_drift/handler.py:90` (token signature), `data_join/handler.py:127` (row key), or `diff_review/handler.py:162` (regex def-line) — those are different transforms.

## Why it matters (vision link)
VISION.md:34 "missing shared helpers in `apps/_lib/` that N apps reimplement." Three copies of an AST formatter will drift in edge-case handling (e.g. adding positional-only or keyword-only support), producing inconsistent signatures across the code-scanning apps.

## Suggested fix
Gate adds `signature(node, max_chars)` (e.g. in an `apps/_lib/` AST helper module) and migrates `change_impact`, `error_path_audit`, and `test_coverage_map` to import it, deleting the local copies; optionally migrate the `code_outline` near-variant with its own cap. Preserve exact output. Observe one smoke per app that a sample function signature renders identically before/after.

## Builder notes
(leave empty; builder fills in what it did + commit)
