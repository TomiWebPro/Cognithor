# [P1] Cache tiktoken encoding in `AppTabManager` token counting (avoid repeated import/lookup per rebuild)

- Status: done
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
Fixed by caching the tokenizer at module scope in `core/app/app_manager.py`.
Added `_TIKTOKEN_ENCODING` + `_TIKTOKEN_AVAILABLE` lazy state and a
`_get_tiktoken_encoding()` helper; `_count_tokens()` now reuses the cached
`cl100k_base` encoder (and caches the "tiktoken absent" result so the failed
import isn't retried each call). The `len(text)//4` ImportError fallback and all
token counts are unchanged; simple lazy global is adequate for single-process
use (a harmless double-init is possible under threads).

Core change was unavoidable: the hot path lives entirely in fix-owned core
(`core/app/app_manager.py:_count_tokens`); there is no app-shaped equivalent
and no dept-owned app dir or gate-owned `apps/_lib/` was touched.

Verified (observe, don't assert): `python3 tests/sim_observe.py` exit 0, full
output read — session completes, `__context_window__` tab renders
`Tokens: 538 / 4,096`. A direct probe confirmed counts are identical across
repeated calls, the encoder object is reused (no per-call re-fetch), and the
tiktoken-unavailable fallback returns `len//4` without crashing.

Commit: `fix: #024 cache tiktoken encoding in AppTabManager token count hot path`
