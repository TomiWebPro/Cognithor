# [P1] Cache tiktoken encoding in `AppTabManager` token counting (avoid repeated import/lookup per rebuild)

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:19-26` (`_count_tokens`)
  - `core/app/app_manager.py:499-577` (`get_agent_context` calls `_count_tokens` when `__context_window__` tab is active)

## Problem
`_count_tokens` currently does:
```py
def _count_tokens(text: str) -> int:
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except ImportError:
        return len(text) // 4
```
This is invoked during context construction (`get_agent_context` computes `used_tokens = _count_tokens(context_without_cw)` when a context window tab is present). Because the agent context is rebuilt every turn (and interfaces refreshed), this path can run frequently; re-importing `tiktoken` and fetching the encoding each call adds avoidable overhead compared to a cached encoder.

## Why it matters (vision link)
VISION.md: “Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy.” While this is CPU/memory overhead rather than prompt tokens, it directly impacts per-turn responsiveness of the core rebuild loop. A small, safe cache is a low-risk leverage/waste reduction.

## Suggested fix
One-session, minimal core-safe change:
1. Cache the encoding at module scope (e.g. lazy-initialized `_TIKTOKEN_ENC` / helper `get_encoding()` once) with graceful fallback to `None` if `tiktoken` is unavailable.
2. Update `_count_tokens` to reuse the cached encoder; keep the existing `len(text)//4` fallback behavior unchanged.
3. Ensure thread-safety is not a concern for typical single-process use, or guard initialization simply; avoid behavior changes to token counts.

Inventive/optional (only if trivial): memoize counts for identical `(id(text)/hash)` within a single `get_agent_context` build is unnecessary; the encoding cache alone is sufficient.

## Builder notes
(leave empty; builder fills in what it did + commit)
