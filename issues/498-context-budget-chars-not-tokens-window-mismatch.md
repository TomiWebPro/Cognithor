# [P1] Context budget is a hardcoded 32k-character ceiling decoupled from the agent's token window — CW tab shows >100% full while compaction never fires

- Status: done
- Area: waste
- Found: 2026-11-28 by cognithor-audit (issue-finder run)
- App/core paths:
  - `core/app/app_manager.py:55-56` — `_DEFAULT_CONTEXT_CHAR_BUDGET = 32000`; comment says "tune via `AppTabManager.context_char_budget`"
  - `core/app/app_manager.py:440,445-447` — `context_char_budget` is a **constructor-only** argument, defaulted to that constant
  - `core/app/app_manager.py:1075,1091-1096` — `_apply_context_budget` gates on `len("\n".join(sections)) <= budget` (characters)
  - `core/app/app_manager.py:1117-1122` — `get_agent_context(..., context_window: int = 4096, ...)` accepts the agent's declared token window
  - `core/app/app_manager.py:1180` — calls `_apply_context_budget(sections, filtered_records)` with no `context_window` argument
  - `core/app/app_manager.py:1229-1236` — displayed `used_tokens` is computed with `len(candidate) // 4` (no-tiktoken fallback) and fed only to the CW render
  - `core/context_window/handler.py:18-21,28` — `pct = (used_tokens / max_tokens) * 100`, rendered as `Usage: {pct:.1f}% full`
  - `api_service/main.py:76`, `sim_agent_service/simulator.py:150`, `cli_service/interactive.py:122` — all three production `AppTabManager(...)` constructions omit `context_char_budget`; grep finds no caller that sets it

## Problem

Issue #041 added the harness's only global anti-bloat guardrail. Its builder chose the "safe default" branch of the suggested fix (a fixed 32,000-**character** ceiling) instead of deriving the budget from `context_window`. The two quantities are in different units and never meet:

```python
# core/app/app_manager.py:1091-1096 — gate is in characters
budget = getattr(self, "context_char_budget", _DEFAULT_CONTEXT_CHAR_BUDGET)  # 32000
total = len("\n".join(sections))          # characters, not tokens
if total <= budget:
    return                                # no compaction
```

`context_window` reaches only `ContextWindowHandler` (via `:1230` / `runner.py` / `simulator.py`), never `_apply_context_budget`. With the deployed no-tiktoken fallback (`used_tokens = len(candidate) // 4`, `:1233`), 32,000 characters ≈ 8,000 tokens ≈ **195% of the default 4,096-token window**, so compaction cannot begin until the agent is already ~2× over its declared window.

Observed directly on this checkout (temp DB, one tab rendering `"x" * 20000`, `get_agent_context(..., show_context_window=True)`):

```
default context_char_budget = 32000
window=4096: ctx_chars=21332 compacted=False cw_used=5333 cw_max=4096 cw_lines=['  Tokens: 5,333 / 4,096', '  Usage: 130.2% full']
window=1024: ctx_chars=21332 compacted=False cw_used=5333 cw_max=1024 cw_lines=['  Tokens: 5,333 / 1,024', '  Usage: 520.8% full']
```

The model is handed ~5,333 tokens against a declared 1,024-token window, the CW tab visibly says `520.8% full`, and **zero** `[compacted:]` markers appear. There is no runtime surface to fix it: `context_char_budget` is set only at construction, and none of the three production constructors pass it, so even an operator who wants the guardrail aligned with a small window cannot do so without a frozen-core edit. Reducing `context_window` through the agent config changes the displayed percentage but not the threshold.

This is not a duplicate of done #041 (which introduced the budget and explicitly left the derivation choice to the builder), #205 (falsy stored `context_window` divergence between runner and simulator), #257/#361 (non-numeric/null `context_window` crashes), #298/#267 (CPU/join waste in the CW fixed-point loop — they accept the 32k gate as given), or #258/#259 (tab classes that escape the budget — they assume the budget itself is meaningful). No issue title or body names the character-budget / token-window decoupling or the >100% CW reading.

## Why it matters (vision link)

`VISION.md:24-25`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." The harness's sole structural guardrail cannot fire below 32k chars, so a small-window agent pays ~5× its declared window on every turn. `VISION.md:33`: "Waste: verbose interfaces, untruncated listings, duplicate context" — this is the untruncated-context case the guardrail was added to prevent. `VISION.md:22-23`: "a human must always be able to step into the agent's shoes" — a human driving the simulator sees a `520.8% full` alarm with no brace command, agent flag or config key that can lower the threshold or trigger compaction, so the world displays pressure the harness ignores.

## Suggested fix

Core-owned change at the shared choke point (no app dirs involved; `core/app/app_manager.py` is the only correct place for a global budget):

1. In `get_agent_context` (`app_manager.py:1117-1180`), derive an effective character budget from `context_window` using the same char↔token mapping as `_count_tokens` (e.g. `context_window * 4` for the no-tiktoken fallback, or `len` of a probe for tiktoken), take `min(derived, self.context_char_budget)` and pass it into `_apply_context_budget`.
2. Expose `context_char_budget` through the same per-agent config path as `context_window` (or add a bounded brace command routed through both dispatch paths) so an operator can lower it at runtime; otherwise even the corrected default is unreachable for unusual windows.
3. Keep compaction ephemeral and keep the CW count post-compaction (`app_manager.py:1180` before `:1229`), so the displayed `Usage:` figure cannot read >100% at the compaction ceiling. Leave stored `interface_text` untouched.
4. Verify by observation, not assertion (`agent.md:27-42`): with a tab rendering 20k chars and `context_window=1024`, drive `python -m cli_service.server -s`, read the CW tab and the compacted marker side by side, and confirm `Usage:` is ≤100% at the ceiling; then confirm an ordinary small session is byte-identical to before. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

