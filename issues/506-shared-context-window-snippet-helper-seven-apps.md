# [P2] Seven apps reimplement a bounded context-window / snippet extractor, and it has already diverged

- Status: done
- Area: leverage
- Found: 2026-11-28 by cognithor-audit (issue-finder)
- App/core paths:
  - `apps/code_gate/handler.py:34` (`SNIP = 40`), `:641-645` — char-window around a regex hit, `_cap()` discards the truncation flag
  - `apps/field_extract/handler.py:49` (`_SNIPPET_CONTEXT = 40`), `:201-203` — same char-window, `_cap_ex()` propagates `snippet_tr` into each row
  - `apps/code_grep/handler.py:209-219` (`_match_text`) — line-window around focus index, prefixes `>` on the focus line, marker `" ...[t]"`
  - `apps/diagnose/handler.py:458-461` — line-window around `focus_line`, 1-based line numbers, `max_chars=max(8000, max_lines * 300)`
  - `apps/patch_sketch/handler.py:205-213` — byte-identical line-window to `diagnose`, same numbering and budget
  - `apps/memory_search/handler.py:52-60` (`_snippet`) — flattens whitespace, `…` ellipses, leading bias `max_chars // 4`
  - `apps/evidence_synth/handler.py:281-285` (`_snippet`) — leading bias `n // 4`, no final cap or truncation flag
  - Contrast: `apps/_lib/output.py:7-16` already owns `truncate_text` / `:19-37` `truncate_lines`, but there is **no** shared "clamp a centered window around a match/focus" primitive
  - `COORDINATION.md:5,19,24` — app-to-app imports are forbidden and only gate may edit `apps/_lib/`, so a policy fix currently has to be made seven times
  - Non-duplication: done #120 owns *loading* source text, done #106 control-char stripping, done #012/#015 generic truncation; open #278/#423 are per-app cap/shape bugs in `memory_search`, not a cross-app helper. No open issue or `proposals/_lib-requests.md` REQUEST names a snapshot/window extractor.

## Problem

Seven handlers independently implement the same non-trivial primitive: locate a match or focus position, clamp a window (char-based or line-based) to the source bounds, then cap the rendered excerpt and report whether it was truncated.

```python
# char-window family
s = max(0, hit.start() - SNIP); e = min(len(line), hit.end() + SNIP)        # code_gate:643, SNIP=40
lo = max(0, match.start() - _SNIPPET_CONTEXT); hi = min(len(search_text), match.end() + _SNIPPET_CONTEXT)  # field_extract:201-202, =40

# line-window family
lo = max(0, idx - context); hi = min(len(lines), idx + context + 1)          # code_grep:213-214
lo, hi = max(0, focus_line - 1 - half), min(len(all_lines), focus_line + half)  # diagnose:459 / patch_sketch:206-207
```

The implementations have already drifted in observable output:

| app | window | truncation signal | decoration |
|---|---|---|---|
| `code_gate:642-645` | chars ±40 | flag **discarded** | none |
| `field_extract:197-203` | chars ±40 | `snippet_tr` propagated to row | none |
| `code_grep:218` | lines ±N | marker `" ...[t]"` | `>` on focus line |
| `diagnose:460-461` | lines ±N | `truncate_text` flag | `N:` line numbers |
| `patch_sketch:211-213` | lines ±N | `truncate_text` flag | `N:` line numbers |
| `memory_search:53-60` | chars from `min(pos) - n//4` | boolean return | `…` ellipses, whitespace flattened |
| `evidence_synth:284-285` | chars from `pos - n//4` | **none** | none |

So the same logical excerpt is reported as truncated in one app, silently clipped in another, and decorated differently in a third. Because `apps/_lib/` is gate-owned and app-to-app imports are forbidden (`COORDINATION.md:5,19,24`), any future correction to this primitive — e.g. making the truncation flag consistent — must be patched in all seven places, and a new eighth app will copy whichever variant it finds first.

## Why it matters (vision link)

`VISION.md:34` names exactly this: "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." `COORDINATION.md:24` makes the shared helper the only sanctioned route (builders must write `proposals/_lib-requests.md`; gate owns `_lib/`). `VISION.md:24-25` raises the stakes — the excerpt is rendered in `generate_interface()` and paid on **every** turn, so a divergent cap/marker is not cosmetic, it changes what the human sees each turn and how much context is consumed.

## Suggested fix

Gate-owned helper plus per-app migrations, one commit per app:

1. Add one primitive to `apps/_lib/output.py` (or a new `apps/_lib/snippet.py`), e.g. `context_window(text, center, *, before, after, max_chars, mode="chars"|"lines", marker=None, number_lines=False, focus_prefix=None) -> tuple[str, bool]`, built on the existing `truncate_text` / `truncate_lines`. It must return an explicit truncated flag and never exceed `max_chars`.
2. Record the request in `proposals/_lib-requests.md` so builders do not open a duplicate helper issue, then migrate the seven apps above in separate builder commits. On the first pass preserve each app's current marker/decoration as arguments so the change is behavior-preserving; converge the marker/flag semantics in a second explicit pass, not silently.
3. Observe, don't assert (agent.md rule 1): in `python -m cli_service.server -s`, execute each of the seven apps with a match near the start, middle and end of a long source, and read the rebuilt interface. Confirm the excerpt is identical to before (or that the newly reported truncation flag is visible) and that no excerpt exceeds its cap. Run `tests/sim_observe.py` and read the full output.
4. No core edit: `core/` is frozen (`VISION.md:12-15`), and the helper belongs entirely in `apps/_lib/`.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
