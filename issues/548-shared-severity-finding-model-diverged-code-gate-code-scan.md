# [P2] Severity/finding model copied into `code_gate` and `code_scan` has already drifted; the two sibling gates disagree on aliases and floor ranking

- Status: done
- Area: leverage
- Found: 2026-11-30 by cognithor-audit (issue-finder run)
- App/core paths:
  - `apps/code_gate/handler.py:22` (`_SEV_RANK`), `:27` (`_SEV_ALIASES`), `:105` (`_summary`), `:108` (`_norm_severity`), `:111` (`_at_floor`), `:112` (`_finding`)
  - `apps/code_scan/handler.py:23` (`_SEV_RANK`), `:26` (`_SEV_ALIASES`), `:148` (`_norm_severity`), `:151` (`_at_floor`), `:152-156` (`_fail_set`), `:163` (`_summary`), `:165` (`_finding`)
  - Gating call sites: `apps/code_gate/handler.py:478,602,688,694` and `apps/code_scan/handler.py:195` — both drive `clean`/`ready`, so the drift reaches the agent's tab
  - `apps/_lib/` exposes only `fs.py`, `interface.py`, `output.py`, `path_guard.py`; there is no severity/finding primitive
  - `proposals/_lib-requests.md:7-50` already queues `apps/_lib/scan.py::collect_source_paths` for #221 — the natural home for these sibling primitives

## Problem

Two scanner apps independently hand-roll the same five-piece severity/finding model. The pieces that must be byte-identical are; the pieces that encode policy already are not.

Identical (modulo the app-id string in `_summary`):

```python
# apps/code_gate/handler.py:112  ==  apps/code_scan/handler.py:165
def _finding(**kv):
    f = {"severity": "medium", "rule": "", "file": "", "line": 0, "symbol": "", "message": "", "reason": ""}
    f.update(kv); return f
# _norm_severity at :108 / :148 is byte-identical; _summary at :105 / :163 differs only by "code_gate" vs "code_scan".
```

Already drifted:

```python
# apps/code_gate/handler.py:111
def _at_floor(sev, floor): return _SEV_RANK.get(sev, 1) >= _SEV_RANK.get(floor, 0)
# apps/code_scan/handler.py:151
def _at_floor(sev, floor): return _SEV_RANK.get(sev, 0) >= _SEV_RANK.get(floor, 0)
```

and the alias tables differ (`apps/code_gate/handler.py:27` vs `apps/code_scan/handler.py:26`):

| user-supplied alias | `code_gate` | `code_scan` |
| --- | --- | --- |
| `severe` | `critical` | unrecognized → `medium` |
| `fatal` | `high` | `critical` |
| `moderate` | `medium` | unrecognized → `medium` |
| `convention` | unrecognized → `medium` | `medium` |
| `refactor` | unrecognized → `medium` | `low` |

This is observable, not cosmetic. `code_scan._fail_set` (`:152-156`) folds `fail_on` through `_norm_severity`, so `fail_on: "fatal"` makes `code_scan` gate on `critical` findings but `code_gate` gate on `high`. Conversely, `code_gate`'s triage path feeds user `findings_json` severities through `_norm_severity` (`:688`) and `_at_floor` (`:694`), so a finding labeled `severe` is preserved as critical there but demoted to medium by `code_scan`; the unknown-rank default (`1` vs `0`) then decides floor inclusion differently on the two paths. Both affect `clean`/`ready` and therefore what the agent sees in the tab.

Apps may not import each other (`COORDINATION.md:5`) and builders may not edit `apps/_lib/` (`COORDINATION.md:24`), so the two copies can only be fixed together through a gate-owned helper.

## Why it matters (vision link)

`VISION.md:34` — "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Here N=2 for a five-function security-gating primitive that has already drifted in two independently observable ways; this is exactly the failure mode the leverage lens warns about. `COORDINATION.md:24` routes the fix through `proposals/_lib-requests.md` as a gate-owned helper, not a core edit or a builder edit to `apps/_lib/`.

## Suggested fix

App-shaped, one session; no `core/` edit and no builder edit to `apps/_lib/`.

1. Add a request to `proposals/_lib-requests.md` extending the already-queued `apps/_lib/scan.py` module (#221, `:7-50`) with severity/finding primitives, e.g.:
   ```python
   SEV_RANK, SEV_ALIASES
   finding(**kv) -> dict
   norm_severity(raw, aliases=SEV_ALIASES) -> (canonical, recognized)
   at_floor(sev, floor, *, unknown_rank=1) -> bool
   scan_summary(app_id, mode, **kv) -> str
   ```
2. Gate lands the helper. Each app passes its *current* alias table and `unknown_rank` as explicit call-site arguments so its own output stays byte-identical; the shared module owns the one canonical implementation and the default finding dict.
3. Builders replace the local `_finding`/`_norm_severity`/`_at_floor`/`_summary` definitions in `code_gate` (`:105-112`) and `code_scan` (`:148-165`) with imports, keeping their result shapes and caps unchanged.
4. Verify by observation, not assertion (`agent.md:27-42`): in `python -m cli_service.server -s`, drive both apps with `fail_on: "fatal"` and a triage/hint input containing severities `severe`, `convention`, `refactor`, and read both `clean`/`ready` plus `severity_counts` with your own eyes. Confirm the two apps now agree per the chosen policy. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.
