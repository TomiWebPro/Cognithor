# [P2] Row-preview renderer (cap → indent → truncation marker) duplicated in 15 apps

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `apps/_lib/output.py` (`truncate_lines` / `truncate_text` exist; no preview-line wrapper)
  - `apps/api_diff/handler.py:650-656`, `apps/call_site_audit/handler.py:427-432`, `apps/change_impact/handler.py:646-652`, `apps/code_grep/handler.py:303-310`, `apps/code_outline/handler.py:460-466`, `apps/commit_message/handler.py:376-381`, `apps/edit_plan/handler.py:545-550`, `apps/html_to_text/handler.py:230-235`, `apps/recipe_book/handler.py:300-302`, `apps/repo_map/handler.py:728-732`, `apps/test_coverage_map/handler.py:547-552`, `apps/test_scaffold/handler.py:356-361`, `apps/test_selector/handler.py:386-393`, `apps/text_diff/handler.py:189-198`, `apps/toolchain_probe/handler.py:701-706`
  - Contrast: `issues/105` (`cap_lines`, list-in/list-out, no char cap or indent), `issues/050` / `issues/071` (interface primitives only)

## Problem

Fifteen `build_interface` `success_lines` closures reimplement the same
presentation wrapper around the shared `truncate_lines`: join capped rows, indent
them two spaces, then append a truncation marker when `pre_trunc` is set.

```python
# apps/api_diff/handler.py:650-656
preview, pre_trunc, _, _ = truncate_lines(
    "\n".join(rows), max_lines=_INTERFACE_LINES, max_chars=_INTERFACE_CHARS,
)
lines.append("")
lines.extend("  " + line for line in preview.splitlines())
if pre_trunc:
    lines.append("  ... (rows truncated)")
```

The copies have already drifted in presentation: `code_grep`/`code_outline`/
`html_to_text` emit `"  ... (preview truncated)"`, `repo_map`/`toolchain_probe`
emit `"  (capped: files/rows/chars)"`, `recipe_book` uses a four-space indent and
no marker, and `text_diff` reports line/char counts. Only the cap+join half is
shared; the indent + flag→marker + blank-line half is copy-pasted 15 times.

`cap_lines` from #105 is not a substitute: it operates on already-rendered
lines, has no char cap or indent, and emits a different
`"... (N more lines omitted)"` marker. #050/#071 share the header/status/error
primitives but never this preview wrapper. No issue or `_lib` request names it.

## Why it matters (vision link)

VISION.md:34: "Leverage: missing shared helpers in `apps/_lib/` that N apps
reimplement." Fifteen copies of a presentation rule — already drifting in
marker wording and indent — is the strongest remaining extraction target in the
app layer. VISION.md:24-25 ("every wasted token ... is paid on EVERY turn") also
favors one auditable place that enforces lean per-turn previews, so a future
tightening does not have to be applied 15 times.

## Suggested fix

Gate-owned `apps/_lib/` change (per COORDINATION.md:19, gate is the sole editor):

1. Add `apps/_lib/output.py::preview_lines(rows, *, max_lines, max_chars, indent="  ", marker="... (truncated)") -> list[str]` that wraps `truncate_lines` and returns the blank-line-separated, indented preview plus an optional marker line.
2. Migrate the 15 named call sites, passing each app's existing `_INTERFACE_*` caps and its current marker/indent string as arguments so rendered output is byte-identical; delete the local wrappers.
3. Observe one smoke per touched app in `python -m cli_service.server -s` — normal output and a truncated result must render exactly as before (no wording snapshots, just read the context).
4. Note this is distinct from already-requested `cap_lines` (#105), text sanitization (#106) and the interface builder (#050).

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.

