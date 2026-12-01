# [P1] Dotted-path JSON field resolver duplicated in 3 apps with divergent contracts

- Status: done
- Area: leverage
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/launch_decision/handler.py:31` (`_MAX_FIELD_DEPTH = 12`), `:136-147` (`_dotted` → `(found, value)`, dict + non-negative list indices, depth-capped), callers `:405,411`
  - `apps/run_diagnose/handler.py:602-608` (`_dotted(obj, path, depth=5)` → `(value, found)`, dict-only, `depth` never read), caller `:652`
  - `apps/run_compose/handler.py:141-152` (`_resolve` → `(value, found)`, list indices incl. negative, no depth cap), caller `:386`
  - `apps/_lib/` — no record/field module; `proposals/_lib-requests.md` has no dotted-path request. Distinct from #159 (literal-name `row_get`/`field`), #104 (config dict), #122/#272 (JSON string→list coercion), #393/#379 (per-app inert settings).

## Problem

Three apps independently reimplement the same "walk a dot-separated path into a decoded JSON record" primitive, and the three contracts disagree on return-tuple order, list-index support, empty-path meaning and depth bounding:

```python
# apps/launch_decision/handler.py:136  -> (found, value)
def _dotted(obj, path: str):
    if not isinstance(path, str) or not path.strip():
        return False, None
    cur = obj
    for part in path.strip().split(".")[:_MAX_FIELD_DEPTH]:
        if isinstance(cur, dict) and part in cur: cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur): cur = cur[int(part)]
        else: return False, None
    return True, cur
```

```python
# apps/run_diagnose/handler.py:602  -> (value, found); dict-only; `depth` is NEVER read
def _dotted(obj, path: str, depth: int = 5):
    cur = obj
    for part in str(path or '').split('.'):
        if not part or not isinstance(cur, dict) or part not in cur: return None, False
        cur = cur[part]
    return cur, True
```

```python
# apps/run_compose/handler.py:141  -> (value, found); list indices incl. negative; no depth cap
def _resolve(obj, dotted: str):
    for seg in [s for s in str(dotted or '').split('.') if s]:
        if isinstance(obj, dict) and seg in obj: obj = obj[seg]
        elif isinstance(obj, list) and seg.lstrip('-').isdigit():
            idx = int(seg)
            if idx < 0 or idx >= len(obj): return (None, False)
            obj = obj[idx]
        else: return (None, False)
    return (obj, True)
```

Verified by executing the three bodies on identical input — source `{"a": [{"b": 7}]}`, model-supplied path `"a.0.b"`:

- `launch_decision` → `(True, 7)` → **found**
- `run_compose` → `(7, True)` → **found**
- `run_diagnose` → `(None, False)` → **missing**, so `_mode_bridge` substitutes the rule `default` or records `reason: "missing"` (`:652-659`)

An empty path is "not found" in the first two but resolves to the **whole object** in `run_compose`. Only `launch_decision` enforces a depth bound (12 segments); `run_diagnose` declares `depth=5` but never uses it, and `run_compose` has none. These paths arrive from model JSON (`check.field`, `mapping_json.source_path`, `fields[].source_path`) and decide launch-gate status, bridge params and compose-merge winners — so the fork changes what a human sees in the rebuilt tab every turn.

## Why it matters (vision link)

`VISION.md:34` names exactly this leverage lens (missing shared helpers that N apps reimplement with drift); `VISION.md:24-25` — context is rebuilt every turn, so the divergence is re-paid every turn; `VISION.md:22-23` — a human stepping into the simulator must see the same world, but the same JSON path yields different verdicts in three apps. `COORDINATION.md:5,24` — apps may not import each other and the gate owns `apps/_lib/`, so the fix belongs in a shared helper, not a core edit.

## Suggested fix

App-shaped, gate-owned, one session:

1. Gate adds `apps/_lib/records.py::get_dotted(obj, path, *, max_depth=12, allow_index=True, allow_negative=False) -> (found, value)` with one documented contract and an enforced depth bound.
2. The three apps alias their local symbol to it via a thin local adapter that preserves each caller's current tuple order, so today's rendered output stays byte-identical except for the deliberately restored depth cap.
3. Observe, don't assert: in `python -m cli_service.server -s`, run one smoke per app feeding a path with a list index (`a.0.b`), an empty path and a 13-segment path, and READ the rebuilt tab. All three must resolve/deny identically. No `core/` edit.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

