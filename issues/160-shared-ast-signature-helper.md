# [P2] AST function-signature renderer duplicated in three code-scanning apps

- Status: done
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
Fixed on `build/test` (commit subject: `fix: 160-shared-ast-signature-helper`).
`apps/_lib/` is gate-owned, so no `_lib/` edit — this is the builder's local
stand-in + filed helper request.

Live-tree audit: the issue named three carriers, but `error_path_audit` is gone
(gate SPEC merge). The canonical `_signature(node, max_chars)` survives,
byte-identical, in exactly two apps: `change_impact:196` and
`test_coverage_map:230` — both render an `ast.FunctionDef` into a capped
`(a, b=1, *args, c, **kw)` string via `truncate_text(..., marker="...")`.
There was no body drift to de-drift, so each got a `#160` stand-in comment only
(no body change), for mechanical replacement when gate lands the helper.

Deliberately NOT touched: `code_outline:92`'s near-variant (includes annotations
and defaults via `_unparse`, caps at module-level `_MAX_SIGNATURE_CHARS`, no
`max_chars` param — a different rendered string, so folding it would change
output; the issue's "optionally migrate" is declined) and the unrelated
`_signature` transforms in `claim_audit`, `data_join` and `diff_review`.

**Shared-helper request filed:** appended
`## REQUEST: apps/_lib/ast_utils.py — signature(node, max_chars) (issue #160)`
to `proposals/_lib-requests.md`, with the proposed pure API, the two exact live
call sites, the code_outline caveat and gate acceptance (byte-identical output,
one smoke per app). Distinct from #141/#121/#158.

**Verification:** a before/after probe over six function shapes (posonly,
kwonly, `*args`/`**kwargs`, empty, long) × six caps plus a `None` node reported
**0 behavior changes**; both touched files pass `py_compile`.
`python3 tests/sim_observe.py` exit 0 (`OBSERVE SESSION COMPLETE`, full output
read); `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new
failures. No core / `_lib` / README.md / BATCH-QUEUE.md / queues edit.
