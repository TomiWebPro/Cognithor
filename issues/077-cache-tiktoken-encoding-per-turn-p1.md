# [P1] Cache tiktoken encoding in `AppTabManager` token counting hot path

- Status: open
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/app/app_manager.py:30-36` (`_count_tokens`)

## Problem
`_count_tokens` is called during context rebuilds (e.g. to populate the context-window tab), but it re-imports and reloads the tokenizer encoding on every invocation:

```python
def _count_tokens(text: str) -> int:
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except ImportError:
        return len(text) // 4
```

Because context is rebuilt every turn, this performs avoidable repeated import/encoding-lookup work on the critical path even though the encoding is constant for the process lifetime.

## Why it matters (vision link)
VISION.md: "Lean and fast: context is rebuilt every turn..." and "Bloat is the enemy." Repeated per-turn tokenizer setup adds needless CPU/latency overhead to every agent interaction. This is an inventive optimization (nobody asked): reduce fixed overhead in the hot path without changing token counts or behavior.

## Suggested fix
One-session, no-behavior-change optimization:
1. In `core/app/app_manager.py`, add a module-level cached encoding (e.g. `_TIKTOKEN_ENCODING = None` and/or `_TIKTOKEN_AVAILABLE` flag) initialized lazily on first successful use.
2. Update `_count_tokens` to reuse the cached encoding for subsequent calls; keep the existing `ImportError` fallback to `len(text) // 4` when `tiktoken` is unavailable.
3. Ensure thread/process safety assumptions remain acceptable for current usage (simple lazy global is sufficient here) and that returned token counts are unchanged.
4. Verify by manual observation that context-window token reporting behaves the same before/after (same counts for the same context) while avoiding repeated `get_encoding` work per call.

## Builder notes
(leave empty; builder fills in what it did + commit)
