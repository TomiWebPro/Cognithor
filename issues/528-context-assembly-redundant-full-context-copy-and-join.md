# [P2] `get_agent_context()` redundantly copies and re-joins the full assembled context every rebuild

- Status: done
- Area: waste
- Found: 2026-11-29 by cognithor-audit (issue-finder, run #issue-finder-2026-11-29)
- App/core paths:
  - `core/app/app_manager.py:1161-1168` — `_format_section()`; the `else` branch at `:1167` splits and re-concatenates `interface_text`
  - `core/app/app_manager.py:1091-1096` — `_apply_context_budget()`; `:1094` joins every section into one string solely to measure its length
  - `core/app/app_manager.py:1180-1182` — the caller immediately re-joins the same `sections` list into `context_without_cw`
  - `core/app/app_manager.py:1187-1196` — `_render_cw_section()` calls `_format_section()` again on every CW fixed-point pass
  - `core/agent/runner.py:139,224` — production builds the context twice per turn, doubling all of the above
  - `sim_agent_service/simulator.py:201` — the rehearsal path calls the same `get_agent_context()`

## Problem

Two sites in the hottest path of the harness build full-size throwaway copies of the assembled context on every turn.

**1. `_format_section()` makes two extra full copies of every tab's interface text for no reason:**

```python
# core/app/app_manager.py:1161-1168
def _format_section(rec, index):
    text = rec.interface_text
    idx = text.find('\n')
    if idx == -1:
        text = f"[tab {index}] {text}"
    else:
        text = f"[tab {index}] {text[:idx]}{text[idx:]}"   # byte-identical to the if branch
    return text
```

`text[:idx] + text[idx:] == text`, so the `else` branch produces exactly the same string as the `if` branch after allocating two full-length slices plus the f-string result. This runs once per open tab on every context build, and again for every CW fixed-point render (`app_manager.py:1187-1196`). The split was presumably left behind when done #230 removed the `(persistent tab)` tag that used to be inserted at `idx`; the insertion is gone but the slicing remains.

**2. The budget check joins the whole context, then the caller joins it again:**

```python
# core/app/app_manager.py:1094
total = len("\n".join(sections))          # full ~32k-char join, discarded
if total <= budget:
    return
...
# core/app/app_manager.py:1182
context_without_cw = "\n".join(sections)  # the identical join, built again
```

`_apply_context_budget()` materializes the entire assembled context into one string only to take `len()`, and `get_agent_context()` reconstructs the identical string two lines later. No behavior depends on the first join. With the runner's two builds per turn (`runner.py:139`, `:224`) and a ~32k-character budget, that is ~128k characters of throwaway slice/join allocation per turn in `_format_section()` plus ~64k from the duplicate budget join — on top of the CW-loop joins already filed as #298/#267.

This is distinct from #298 (the CW fixed-point loop's 3-4 full joins at `:1171-1247`), #267 (the single dead `with_cw = ...` assignment at `:1219`), #230 (the persistent-tab tag that was removed from `_format_section`), and #498 (the character-budget vs token-window unit mismatch). None names `:1094`, `:1167` or `:1182`. The rendered context is unchanged by any of these fixes, so this is pure CPU/allocation waste, not token bloat — the same class the repo already treats as file-worthy in #267/#298.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." VISION.md:27 — "Lean and fast." VISION.md:33 — "Waste: verbose interfaces, untruncated listings, duplicate context"; these are duplicate full-context materializations. Because both dispatch paths funnel through `get_agent_context()` (`agent.md` rule 1; `simulator.py:201`), the waste is paid in both rehearsal and production.

## Suggested fix

1. In `core/app/app_manager.py:1161-1168`, drop the `idx` split entirely and use `text = f"[tab {index}] {text}"` for both branches (or simply `return f"[tab {index}] {rec.interface_text}"`), preserving byte-identical output.
2. Change `_apply_context_budget()` to accept a precomputed length (running `sum(len(s) for s in sections) + len(sections) - 1`) or the already-joined string, and have `get_agent_context()` pass it in so `:1094` and `:1182` share one join.
3. Verify by observation, not assertions (agent.md rule 1): capture `get_agent_context()` output before and after on a session with several large tabs and a forced compaction, and confirm it is byte-identical; then run `python -m cli_service.server -s` and read the rebuilt context in the simulator.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.
