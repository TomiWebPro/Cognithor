# [P1] Cache tiktoken encoding in `AppTabManager` token counting hot path

- Status: done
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
Verified already fixed in code; no new code change required. Issue #077
duplicates the already-done #024 ("cache tiktoken encoding in AppTabManager
token count hot path"). Its fix (commit 3f85859) added exactly the four steps
this issue asks for in `core/app/app_manager.py`: module-level
`_TIKTOKEN_ENCODING = None` / `_TIKTOKEN_AVAILABLE = True`, a lazy
`_get_tiktoken_encoding()` that imports `tiktoken` and fetches `cl100k_base`
only on first use (caching both the encoder and the unavailable result), and
`_count_tokens()` reusing it with the unchanged `len(text) // 4` fallback.
The line refs in the issue are stale. This mirrors prior "already fixed and
verified" fixes (#049, #036, #021).

Focused observation (READ, not asserted): imported `core.app.app_manager`
and wrapped `builtins.__import__` — across 5 `_count_tokens(...)` calls there
was exactly 1 `tiktoken` import attempt (the first), after which
`_TIKTOKEN_AVAILABLE=False` short-circuits all further lookups. Counts were
stable for identical text (10, 10) and scaled with input (15). tiktoken is
not installed in this env, so the exercised path is the fallback, but the
cached "unavailable" flag is confirmed either way; token counts and behavior
are unchanged.

Observation (READ, not asserted): `python3 tests/sim_observe.py` exited 0
(1624 lines, no tracebacks). Read the full session: all 51 manifests OK;
open → execute → read context worked across list_directory / write→read /
terminal / file_watch / edit_file; protocol-loop and past-action parity
sections present; #041 context-window usage (this is `_count_tokens` output
surfaced to the human) reported `Tokens: 5,333 / 4,096` (default),
`5,367 / 4,096` (budgeted), `5,396 / 4,096` (restored) — consistent per-turn
token reporting with no repeated-encoding errors anywhere in the run. Tail:
`#076 ringing banner across 3 turns: [True, False, False]` (only the 1st
turn True), `#076 compact reminder across 3 turns: [False, True, True]`,
then `OBSERVE SESSION COMPLETE — read the above as the agent would.`

Selection note: the three open P0s (088 fetch_url/net, 095 sqlite_query/fs,
099 python_sandbox/dev) all require edits inside dept-owned app dirs, which
the fix role must not touch, so I fell through to the oldest workable P1.
#077 is the oldest open P1 whose suggested fix lives in code the fix role
owns (`core/app/app_manager.py`); the older open P1s (015, 023, 030, 031,
046, 051, 053, 056, 057, 059, 061, 065, 066, 069-071) all target dept-owned
app dirs and/or the gate-owned `apps/_lib/`.

Commit: `fix: #077 cache tiktoken encoding already implemented and verified`
