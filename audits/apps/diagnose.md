---
app_id: diagnose
src_hash: c00e9cad57bcf47f
verdict: KEEP+FIX
token_delta_per_turn: 0
reviewed_at: 2026-11-25T23:30:00+00:00
---

# diagnose

## Benefit
Real. A coding agent that receives a failing pytest log has to parse counts,
per-test reasons, tracebacks and candidate causes by hand. `diagnose` turns
that into capped rows (`report`), ordered frames (`explain`), an inert repro
(`repro`), cause clusters (`cluster`), ranked hypotheses with a discriminating
test (`causes`) and suspect commits (`blame`) in one tab. Without it the agent
spends 2–5 extra turns re-reading the same log and usually loses the exact
assertion text. It is not a duplicate of `code_scan` (static code/diff findings)
or `run_diagnose` (plan adherence / shape / lineage).

## Overlap
- `code_gate` triage also ranks findings, but from static findings, not runtime
  test logs; it hands off to `diagnose` for reproduction.
- `patch_sketch` builds a patch from a diagnosis; it consumes `diagnose` output,
  so the pair is a chain, not a duplicate.
- `run_diagnose` is adjacent but answers a different question (did the run follow
  the plan / do shapes and lineage agree).
Verdict: keep; no merge.

## State
Tab state is authoritative (`diagnose_state` in the tab params); module `_STATE`
is only the tab-less fallback. That is the right shape: one labeled tab resumes
without re-pasting. The problem is the result echo: every execute returns
`state_json` (about 1.3 KB / 330 tokens in the 2-failure sample) even when the
tab already holds the same state. The agent pays that once per execute and it
is persisted into the command result. Hold the same state, but return
`state_json` only for tab-less/offline calls (or cap it to a short summary when
`tab_label` is present).

## Settings
Four settings: `max_rows` (30), `max_chars` (240), `top_k` (5),
`working_dir` (""). All four are read by the handler; no phantom settings.
This is the right granularity: caps plus the path default. Do not add more
internal knobs.

## Token cost
Measured with a 2-failure pytest log:
- empty tab: 35 tokens;
- post-execute tab: 75 tokens (the useful digest, paid every turn while open);
- execute result: 693 tokens, of which `state_json` is ~330 and duplicated;
- past action: compact `past_action_summary`, not the full result.
The per-turn cost is fine. The one-shot result is the waste. Cutting
`state_json` when a tab is present saves roughly 300 tokens per execute with no
loss of resumability.

## Prompt / guide
The empty tab says `Run execute with {"mode":"report","text":"..."}`; that is
one good example, but six modes are invisible. A small model will not guess
`causes` or `blame`. The error path already lists valid modes (verify with an
unknown mode), which is the right cheap fallback. Add one compact line to the
empty interface only: `Modes: report|explain|repro|cluster|causes|blame`. It is
not paid after the first execute because the request block is replaced by the
result digest.

## Observability / safety
Read-only, stdlib, path-guarded reads, no execution or writes. The simulator
shows the same tab and errors. Module `_STATE` is agent-keyed fallback only; no
cross-agent path found. Safe defaults.

## Highest-leverage change
1. In `execute`, drop or cap `state_json` in the returned result when
   `_tab_label`/`tab_label` is present (the tab is authoritative).
2. Add the one-line `Modes:` hint to the empty interface.
Expected: ~300 fewer tokens per execute, no per-turn increase after the first
execute; S effort.

## Verdict and estimate
KEEP+FIX. Per-turn delta 0; per-execute delta about -300 tokens. Effort S.
