# [P2] get_agent_context re-tokenizes the entire assembled context twice per turn for the CW count

- Status: open
- Area: waste
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `core/app/app_manager.py:850` (`context_without_cw = "\n".join(sections)` — the full assembled context)
  - `core/app/app_manager.py:889-892` (two full-context `_count_tokens` calls)
  - `core/app/app_manager.py:41-45` (`_count_tokens` runs `enc.encode(text)` over the whole string)
  - Related: #017 (correctness of the count), #024 (done) / #077 (open) (encoder-object caching)

## Problem
Every `get_agent_context()` build with `__context_window__` visible encodes the entire ~24k-character context string twice:

```python
# core/app/app_manager.py:889-892
used_tokens = _count_tokens(context_without_cw)   # ENCODE #1: full context
with_cw = _render_cw_section(used_tokens)
if with_cw:
    used_tokens = _count_tokens(with_cw)          # ENCODE #2: same full context + small CW section
```

Encode #1 produces a throwaway candidate count used only to render a CW interface that is immediately discarded. Encode #2 re-tokenizes the identical body plus the small `__context_window__` section (~26 tokens) to get the real count. The two strings differ only by that small section, yet the whole body is re-encoded from scratch. This runs once per turn for every agent with `show_context_window=True`.

This is distinct from #024/#077, which only cache the *encoder object* (`tiktoken.get_encoding("cl100k_base")`) — #024's own note even calls memoizing counts "unnecessary." It is also distinct from #017's correctness concern: #017 mandated "at most one extra recalculation per build" but never examined the cost of that recalculation, which is exactly the second full encode flagged here.

## Why it matters (vision link)
VISION.md:24-25 "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy" and the waste lens at VISION.md:33 ("redundant repeated work ... re-encode"). Encoding ~24k chars twice on the per-turn critical path is pure avoidable CPU work.

## Suggested fix
Core change is unavoidable (the hot path is entirely in `AppTabManager`). In one session: render the CW section once with a placeholder count, assemble `with_cw`, call `_count_tokens(with_cw)` exactly once, then re-render/append the CW section with the final count; or count only the CW-section delta incrementally from a cached per-build encode. Preserve #017's guarantee that the displayed count includes the CW tab itself. Observe in `python main.py -s` that the reported token count still equals the actual full-context count (delta 0) and is stable across repeated builds.

## Builder notes
(leave empty; builder fills in what it did + commit)
