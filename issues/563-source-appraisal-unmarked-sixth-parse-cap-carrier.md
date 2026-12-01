# [P2] `source_appraisal._parse_int` is an unmarked 6th `parse_cap` carrier — gate's shared-helper migration will silently miss it

- Status: done
- Area: leverage
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/source_appraisal/handler.py:97-106` — `def _parse_int(value, default: int, lo: int, hi: int)` — body byte-identical to the canonical `#159 parse_cap` except for the function name and missing docstring; call sites at `:449`, `:453`, `:457` (`max_docs`, `max_rows`, `max_chars`)
  - `issues/159-shared-tab-authoritative-state-helpers.md:52-55` — enumerates exactly **5** live `parse_cap` carriers (`answer`, `generality_audit`, `query_reformer`, `source_dedup`, `temporal_audit`)
  - `proposals/_lib-requests.md:2488-2492` — same 5-carrier list for the gate-owned `apps/_lib/state.py::parse_cap` request
  - `issues/159-shared-tab-authoritative-state-helpers.md:56-59` and `proposals/_lib-requests.md:2493-2496` — `source_appraisal` appears in the `row_get` carrier list only (`:525` in the handler, carrying a `#159` stand-in marker), never in the `parse_cap` list
  - The 5 marked carriers: `apps/answer/handler.py:78-79`, `apps/generality_audit/handler.py:143-144`, `apps/query_reformer/handler.py:78-79`, `apps/source_dedup/handler.py:96-97`, `apps/temporal_audit/handler.py:96-97` — each preceded by `# #159 stand-in: gate lands apps/_lib/state.py::parse_cap; drop local copy.`; `source_appraisal:97` has **no** such marker

## Problem

Issue #159 standardized `(value, ok)` int-cap coercion into one byte-identical
canonical body and marked each carrier so gate can mechanically replace it when
`apps/_lib/state.py::parse_cap` lands. The canonical body is:

```python
# apps/answer/handler.py:79-89 (canonical, #159-marked at :78)
def _parse_cap(value, default: int, lo: int, hi: int):
    """Return (value, ok). None/'' = default; bad/out-of-range = (default, False)."""
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True
```

`source_appraisal` carries the identical logic under a different name and with
no `#159` stand-in marker:

```python
# apps/source_appraisal/handler.py:97-106
def _parse_int(value, default: int, lo: int, hi: int):
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True
```

An AST comparison of all six functions confirms the five marked bodies are
byte-identical to each other and `source_appraisal._parse_int` differs only by
the missing docstring and the `_int` vs `_cap` name — semantics are identical.
Yet neither #159 nor the gate proposal names `source_appraisal` as a
`parse_cap` carrier (it is listed only for `row_get`).

Consequence: when gate lands `state.py::parse_cap` and migrates the five
mechanically-marked copies, this sixth copy stays behind. Any future cap-policy
fix applied to the shared helper will silently skip `source_appraisal`, and the
"one shared helper, zero local copies" acceptance criterion in #159 will not
actually hold.

This is not a duplicate of #159 (which fixed and marked five carriers and does
not name this function), #201 (which covers `_parse_float` / NaN finite-float
coercion in a disjoint set of apps), or any `row_get` finding (that migration is
separately marked at `:525` and already tracked).

## Why it matters (vision link)

VISION.md:34 — "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement." COORDINATION.md:24 — gate is the sole editor of `apps/_lib/`, so
builders rely on a complete carrier list to know what to migrate. A hidden
sixth carrier defeats the mechanical marker scheme #159 was built around and
leaves the app on a divergent code path the shared helper was meant to retire.
The fix is app-local plus one line in the gate-owned request — no frozen-core
edit, consistent with extension-only growth (VISION.md:12-15).

## Suggested fix

One session, coordinated with (but not blocking on) the pending `state.py`
migration:

1. In `apps/source_appraisal/handler.py`: rename `_parse_int` → `_parse_cap`,
   add the canonical docstring, and add the marker line
   `# #159 stand-in: gate lands apps/_lib/state.py::parse_cap; drop local copy.`
   immediately above it. Do **not** change behavior or call sites at
   `:449/:453/:457` — the body is already semantically identical, so rendered
   output is unchanged.
2. Update the carrier lists in `issues/159-shared-tab-authoritative-state-helpers.md:52-55`
   and `proposals/_lib-requests.md:2488-2492` to include `source_appraisal:97`,
   so gate migrates all six copies together. Builder notes: this is the one
   issue where editing an existing issue/proposal file is in scope — do not
   flip any Status fields.
3. Do not touch `_parse_float` (#201), `row_get`, `config_schema`, caps, or any
   frozen-core file.
4. Verify by observation, not assertion (agent.md testing rule 1): in
   `python -m cli_service.server -s`, execute `source_appraisal` with an
   out-of-range `max_docs` and a valid one, and READ the rebuilt context —
   the out-of-range value must still produce the same structured
   `promo_threshold/max_docs/max_rows/max_chars out of range` error and the
   valid case identical rendered caps as before.

## Builder notes
Verified on main 2026-12-02: fix present + targeted smokes green.
