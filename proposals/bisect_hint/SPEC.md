# Proposal: `bisect_hint` (dev)

Status: accepted by gate (2026-11-18) — queued in `queues/dev.md`; not built yet. Queue rank: second among the unbuilt entries of `queues/dev.md` (behind `hypothesis_ranker`). See `proposals/README.md`.

## Purpose (the weakness)
The coding loop can reproduce a failure (`bug_repro`), explain a traceback
(`traceback_explain`), group repeated failures (`failure_cluster`), rank root
*cause categories* (`hypothesis_ranker`, pending), audit untested paths
(`error_path_audit`) and measure one symbol's blast radius
(`change_impact`/`call_site_audit`). The `git` app exposes raw `log`/`diff`/
`status`. What is missing is the bridge: **which commit most likely introduced
this regression?**

Agents therefore:

1. **Blame the most recent commit by default.** Without a ranking, the newest
   change wins even when the failure signature matches an older commit's files
   or message; the agent fixes the wrong code and re-derives the diagnosis on
   the next turn.
2. **Re-scan the log by eye every turn.** A human stepping into the simulator
   sees a flat `git log` list, not a scored candidate set with matched signals
   and a concrete next verification step (VISION.md lens #3).
3. **Have no cheap first move before a real bisect.** A full `git bisect` is
   expensive and mutating; the agent needs a read-only, offline shortlist of
   the 3–5 commits worth inspecting first, with the exact `git diff <hash>`
   handoff to verify each.

`bisect_hint` is a deterministic offline **tab-state commit ranker**: take a
capped git-log-shaped commit list (`{hash, date?, message, files?, author?}`
straight from `git.log`) plus a failure signature (tokens from
`bug_repro`/`traceback_explain`/`failure_cluster`, and an optional suspect
file/symbol from `change_impact`), score each commit by (a) normalized token
overlap between its message/files and the failure signature, (b) a path/symbol
match against the suspect file, and (c) a configurable recency weight, then
emit capped ranked candidates with matched signals, a `tie` flag, a compact
report and ready-to-paste `git.log` / `git.diff` / `change_impact` /
`bug_repro` / `test_selector` handoffs. Commit hashes, files and messages are
**data only** — the app never runs git, reads a file or executes anything.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "bisect_hint",
    "name": "Bisect Hint",
    "description": (
        "Deterministic offline commit-rank hint for the coding loop: score a "
        "git-log-shaped commit list against a failure signature (token overlap "
        "+ suspect-path match + recency), emit capped ranked candidates with "
        "matched signals, a tie flag and ready-to-paste git/impact/repro/test "
        "handoffs. Data only — never runs git or reads files."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "rank|set_commits|set_failure|clear (default rank).", "required": False, "default": "rank", "enum": ["rank", "set_commits", "set_failure", "clear"]},
        {"name": "commits", "type": "list", "description": "For set_commits: [{hash, date?, message, files?, author?}] from git.log (a JSON string is also accepted). Explicit commits seed state.", "required": False},
        {"name": "failure", "type": "dict", "description": "For set_failure: {tokens?, signature?, file?, symbol?} from bug_repro/traceback_explain/failure_cluster/change_impact (JSON string also accepted).", "required": False},
        {"name": "tokens", "type": "string", "description": "Comma-separated failure tokens (set_failure convenience).", "required": False, "default": ""},
        {"name": "signature", "type": "string", "description": "Free-text failure signature line to tokenize (set_failure convenience).", "required": False, "default": ""},
        {"name": "suspect_file", "type": "string", "description": "Optional suspect path/token; matched against each commit's files.", "required": False, "default": ""},
        {"name": "suspect_symbol", "type": "string", "description": "Optional suspect symbol; matched against message/files tokens.", "required": False, "default": ""},
        {"name": "recency_weight", "type": "number", "description": "Weight of the recency term vs token/path terms (0..1).", "required": False, "default": 0.3},
        {"name": "top_k", "type": "integer", "description": "Max ranked candidates emitted (1-15).", "required": False, "default": 5},
        {"name": "max_commits", "type": "integer", "description": "Max commits retained (1-50).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per message/path/token char cap (max 1000).", "required": False, "default": 300},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied (an empty ranking is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "candidates", "type": "list", "description": "Capped [{hash, score, signals:{token_matches, path_match, recency}, date, message, tie}] rows, highest score first (rank).", "required": False},
        {"name": "top", "type": "string", "description": "Top candidate hash (empty when no commits/failure).", "required": False},
        {"name": "tie", "type": "boolean", "description": "True when the top two scores are within 0.05 — inspect both.", "required": False},
        {"name": "scored_count", "type": "integer", "description": "Number of commits scored.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable ranked shortlist with matched signals.", "required": False},
        {"name": "git_diff_hint", "type": "string", "description": "Ready-to-paste git.diff params for the top candidate.", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Ready-to-paste change_impact / call_site_audit params for the top candidate's files/symbol.", "required": False},
        {"name": "repro_hint", "type": "string", "description": "Ready-to-paste bug_repro / traceback_explain params seeded with the matched failure tokens.", "required": False},
        {"name": "test_hint", "type": "string", "description": "Ready-to-paste test_selector params for paths touched by the top candidate.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when commits/candidates/tokens/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, malformed JSON, bad caps or commits/failure without usable fields.", "required": False},
    ],
    "config_schema": [
        {"name": "recency_weight", "type": "number", "label": "Recency Weight", "description": "Weight of recency vs token/path terms (0..1).", "required": False, "default": 0.3},
        {"name": "top_k", "type": "integer", "label": "Top K", "description": "Max candidates emitted (1-15).", "required": False, "default": 5},
        {"name": "max_commits", "type": "integer", "label": "Max Commits", "description": "Maximum commits retained (1-50).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per message/path/token char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `BisectHintHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no subprocess, no file reads.
- **State:** module dict keyed by `agent_id` holding `{commits[], failure{}}`
  (the `claim_verdict`/`run_log` module-dict pattern). An explicit
  `commits`/`failure` param always wins so a human can seed/transplant state.
  Echo the current shortlist to this app's own tab via `_update_tabs` under the
  same `_tab_label` so it survives the per-turn context rebuild. Harness keys
  are trusted/injected (issue #107); read caps via `ctx.get_app_config` with an
  in-action fallback.
- **Scoring (deterministic, stdlib `json`/`re`/`collections`):** tokenize each
  commit's `message` + `files` (lowercase, split on non-alphanumerics, drop
  short stop-tokens); `token_matches = |failure_tokens ∩ commit_tokens|`;
  `path_match` = 1 when a suspect path/symbol token is a substring of any
  commit file/message token else 0; `recency` = normalized rank by `date` (or
  input order when dates absent), newest = 1. `score = (token_matches +
  path_match) / max(1, len(failure_tokens)) * (1 - recency_weight) + recency *
  recency_weight`, clamped to 0..1. Sort by `(-score, hash)` for a stable order;
  `tie` when the top two scores differ by < 0.05. Never invents a hash or a
  number that was not derived from the inputs.
- **Ops:** `set_commits` / `set_failure` register capped, char-trimmed state;
  `rank` computes and renders the shortlist + four handoffs; `clear` wipes
  state. Empty state, malformed JSON, invalid op or bad caps → clean
  `success=False` errors (an empty ranking with valid-but-nonmatching inputs is
  `success=True` with `scored_count=N`, `top=""`).
- **generate_interface:** `interface.build_interface` — header
  `[bisect_hint] (label)`, `Scored: N  Top: <hash> (0.xx)  Tie: yes/no`, capped
  numbered `1. <hash> 0.xx [tok=2 path=1 rec=0.7] <message>` rows via
  `output.truncate_lines` (~40 lines), then the four ready-to-paste hints.
  Empty hint: `execute with {"op":"set_commits","commits":[...]}` then
  `{"op":"set_failure","tokens":"..."}`.
- **get_action_summary:** `bisect_hint: scored N commits, top=<hash> score=0.xx tie=<bool>`.
- **Safety:** deterministic, tab-state only, stdlib only; no git/subprocess/
  network/file I/O, no writes, no execution, no secrets; bounded commits,
  candidates, tokens and chars. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `bisect_hint`.
2. `{"open_app": "bisect_hint", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `set_commits` with 5 commits, e.g. `a1` newest message "bump deps", `a3`
   message "refactor cache eviction" touching `cache/store.py`.
4. `set_failure` `{"tokens":"cache, eviction, KeyError","suspect_file":"cache/store.py"}`.
5. `{"command":"execute","app_id":"bisect_hint","action":{"op":"rank"}}` →
   READ `Scored: 5  Top: a3 (0.xx)` with `tok=... path=1`, a second row,
   `Tie: no`, and non-empty `git_diff_hint` / `impact_hint` / `repro_hint` /
   `test_hint` ready-to-paste params.
6. `{"op":"rank","recency_weight":0.9}` → READ the newest commit (`a1`) move
   up the ranking — the recency term is visibly doing work.
7. `set_failure {"tokens":"cache, eviction", "suspect_file":""}` with two
   commits tied on score → READ `Tie: yes` and the "inspect both" note.
8. `rank` with an empty commit list, malformed `commits` JSON, or
   `top_k=99` → READ clean `success=False` errors; `max_commits=2` on 5
   commits → READ `truncated=true`.
9. `{"list_tabs": true}` → confirm a single bisect-hint tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the diagnosis layer of the coding loop, beside `git` (raw
history), `bug_repro`/`traceback_explain` (one failure) and `hypothesis_ranker`
(cause categories) — tab-state only, stdlib, no new shared helper.
Queue rank: **second among the unbuilt dev proposals — directly behind
`hypothesis_ranker`** (whose older note says "rank third", from when
`failure_cluster` and `change_brief` were still pending; both are now built).
Together the two answer complementary questions: hypothesis_ranker says
*what kind of bug*, bisect_hint says *which commit likely brought it in*, with
ready-to-paste `git diff <hash>` verification. Distinct from `git` (raw log/
diff/commit operations, no ranking), `hypothesis_ranker` (fixed cause-category
table, no commits), `failure_cluster` (test-signature grouping, no history),
`change_impact`/`call_site_audit` (one symbol's impact), `bug_repro`/
`traceback_explain` (single failure, no commit attribution) and
`flaky_detector` (cross-run test stability). Proposed by ideate 2026-11-18.
