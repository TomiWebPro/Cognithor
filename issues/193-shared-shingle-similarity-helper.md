# [P2] Three apps reimplement token-shingle Dice similarity with divergent semantics; no shared helper

- Status: done
- Area: leverage
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/code_scan/handler.py:665-673` (`_shingles` / `_dice` for clone detection)
  - `apps/diagnose/handler.py:660-667` (`_shingles` / `_dice` for failure clustering)
  - `apps/source_dedup/handler.py:172-188` (`_shingles` / `_dice` for source dedup)
  - Same abstraction, set-Jaccard variants: `apps/evidence_synth/handler.py:160-166`, `apps/source_compare/handler.py:121-126`
  - `apps/_lib/` — `fs.py`, `interface.py`, `output.py`, `path_guard.py`; no similarity helper

## Problem

Three apps independently reimplement 2/3-gram token shingling plus a Dice coefficient, and the copies have already drifted into three different scoring policies:

```python
# code_scan:665-673  — multiset Counter, sum-denominator, returns a tuple
def _shingles(toks):
    sh = Counter()
    for i in range(len(toks) - 1): sh[(toks[i], toks[i + 1])] += 1
    for i in range(len(toks) - 2): sh[(toks[i], toks[i + 1], toks[i + 2])] += 1
    return sh
def _dice(a, b):
    shared = sum((a & b).values()); total = sum(a.values()) + sum(b.values())
    return (2.0 * shared / total if total else 0.0), shared          # (score, count)

# diagnose:660-667  — set of joined strings, empty/empty -> 1.0, rounded
def _shingles(tokens):
    toks, out = sorted(tokens), set()
    for i in range(len(toks) - 1): out.add(toks[i] + " " + toks[i + 1])
    for i in range(len(toks) - 2): out.add(toks[i] + " " + toks[i + 1] + " " + toks[i + 2])
    return frozenset(out)
def _dice(a, b):
    if not a or not b: return 1.0 if not a and not b else 0.0
    return round(2.0 * len(a & b) / (len(a) + len(b)), 4)

# source_dedup:172-188  — multiset Counter, min/max denominator, clamped
def _shingles(tokens: list[str]) -> Counter: ...
def _dice(a: Counter, b: Counter) -> float:
    if not a or not b: return 0.0
    denom = sum((max(a.get(k, 0), b.get(k, 0)) for k in a.keys() | b.keys()))
    numer = sum(min(a.get(k, 0), b.get(k, 0)) for k in a.keys() | b.keys())
    return max(0.0, min(1.0, numer / denom))
```

Two empty token streams score **1.0** in `diagnose` but **0.0** in `source_dedup` and `code_scan`; otherwise-identical inputs get different scores from the min/max vs `2·shared/total` denominators, and only `code_scan` also returns the intersection count. Because apps may not import each other (COORDINATION.md:5), every fix must be made three times and the divergence will keep growing. Two more apps carry the same token-overlap idea as set Jaccard (`evidence_synth`, `source_compare`).

No existing issue or `_lib` request covers this: #160 is AST-signature rendering, #105/#106 are text sanitization/loading, #120/#121 are field cap/dedupe and JSON-list coercion, #181 is boolean coercion. A grep of `issues/` and `proposals/_lib-requests.md` for `shingle`, `_dice` and `similarity` turns up nothing.

## Why it matters (vision link)

VISION.md:34 "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement"; COORDINATION.md:5 "Apps import only `core.app.app_manager.AppHandler` + `apps._lib.*`, never each other"; COORDINATION.md:24 directs a missing helper to `proposals/_lib-requests.md` with gate as sole `_lib/` editor. Three scoring policies behind one name mean an agent comparing clone-detection, dedup and clustering results cannot reason about what the thresholds mean.

## Suggested fix

Gate-owned helper + app follow-up, no core edits:

1. File a request in `proposals/_lib-requests.md` for `apps/_lib/similarity.py` exposing `text_shingles(tokens, n=(2, 3)) -> Counter`, `dice(a, b) -> float` and `jaccard(a, b) -> float`, with one documented empty-input policy (recommend `0.0` for both-empty, matching the two Counter-based apps) and one denominator convention. Gate lands the helper; builders may not edit `apps/_lib/` (COORDINATION.md hard rule 2).
2. Replace the three `_shingles` / `_dice` pairs with imports, preserving each caller's threshold semantics where deliberate. If `code_scan` still needs the intersection count, expose it via a separate explicit helper rather than a scalar function that sometimes returns a tuple. Fold in `evidence_synth` / `source_compare` in the same pass if their Jaccard policy matches.
3. Observe via `python -m cli_service.server -s` on one fixture across `code_scan` (clone pairs), `diagnose` (failure clusters) and `source_dedup` (duplicate sources): all still return sane ranked groups, and any intentional score/threshold change is called out in the commit.

## Builder notes
Fixed on `build/test` (commit subject: `fix: 193 shared shingle/Dice similarity helper`). No `apps/_lib/` edit (gate owns it) and no core / README / BATCH-QUEUE / queues edit — per COORDINATION.md hard rule 2 a gate request was appended to `proposals/_lib-requests.md` (`apps/_lib/similarity.py`: `text_shingles`, `dice_shared`, `dice`, `jaccard`). Because apps may not import each other and the helper has not landed, the three Dice consumers (`code_scan` clones, `diagnose` cluster, `source_dedup` analyze) now each carry the **same byte-identical stand-in block** with the `#193` marker, so gate can replace it with a single import; a `diff` of the three blocks is empty. One policy everywhere: `Counter` 2/3-gram shingles, `dice = Σmin/Σmax` clamped to `[0,1]`, both-empty → `0.0`. `code_scan` uses `dice_shared()` so its "N shared" clone message is preserved; `source_dedup` behavior is unchanged (it already used this denominator). Two deliberate score changes, called out here: `diagnose` moved from set-Dice (`2·|∩|/(|A|+|B|)`, both-empty `1.0`) to the canonical denominator, so partial overlaps score lower under its unchanged `0.55` default threshold while identical signatures still score `1.0`; and `code_scan`'s unreachable `<3 tokens` whole-tuple shingle branch was dropped (`run_clones` enforces `min_tokens >= 4`). `evidence_synth` / `source_compare` keep their deliberate set-Jaccard both-empty → `1.0` "empty == empty" identity policy local; the gate request asks for an explicit `both_empty` argument before folding them in. Observed all three execute paths on inline fixtures: `code_scan` clones → 1 near-clone (0.83, 19 shared); `diagnose` cluster → 2 groups with the two identical failures grouped; `source_dedup` analyze → 3 raw / 2 distinct / 1 collapsed. Direct boundary probe: both-empty `1.0 → 0.0`, identical `1.0 → 1.0`, partial `0.3333 → 0.2` (expected unification). All three files pass `py_compile`. `python3 tests/sim_observe.py` exit 0; `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed, no new failures.

