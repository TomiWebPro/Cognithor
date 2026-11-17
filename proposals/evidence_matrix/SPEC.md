# Proposal: `evidence_matrix` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/evidence_matrix/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop is now `web_search` → `fetch_url` → `html_to_text` →
`source_notebook` → (`stage_digest`). `source_notebook` is a good **evidence
ledger**: it stores sources with one claim + quote each and can emit a
citation-ready draft. But it cannot answer the two questions that actually
drive a research loop to a stop:

1. **Do my sources agree?** `source_notebook` records what each source claims,
   but never reconciles claims across sources. If source A supports a claim and
   source B contradicts it, the agent gets no signal — it may quote both and
   ship a self-contradictory answer.
2. **Which questions are actually answered, and can I stop?** There is no
   coverage view: no mapping of research questions → supporting evidence, no
   list of questions with *no* evidence (gaps), and no readiness signal. So
   research loops either stop too early on a single weak source or spin
   forever because "done" is undefined.

`evidence_matrix` is a per-agent **synthesis/decision layer** held entirely in
tab state: define research questions, attach evidence rows (claim + source ref
+ stance `supports`/`contradicts`/`neutral` + confidence), and render a
question×claim matrix that surfaces **conflicts** (a claim with both stances)
and **gaps** (a question with no evidence), plus a compact `readiness` signal.
It is deliberately distinct from `source_notebook` (which *stores* evidence)
and `stage_digest` (which *summarizes tabs*): this app reasons *over* evidence
to decide what to research next. No network/filesystem I/O — evidence is
supplied explicitly by the agent (e.g. copied from `source_notebook` rows), so
the app stays extension-only and fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "evidence_matrix",
    "name": "Evidence Matrix",
    "description": (
        "Per-agent research synthesis layer held in tab state: track questions "
        "and evidence (claim + source + stance + confidence), surface "
        "contradictions and coverage gaps, and report research readiness. "
        "No network or filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "add_question|add_evidence|set_stance|list|matrix|clear (default matrix).", "required": False, "default": "matrix", "enum": ["add_question", "add_evidence", "set_stance", "list", "matrix", "clear"]},
        {"name": "question", "type": "string", "description": "Research question text for op=add_question.", "required": False},
        {"name": "question_index", "type": "integer", "description": "1-based question row for add_evidence/set_stance.", "required": False},
        {"name": "claim", "type": "string", "description": "Claim text for op=add_evidence.", "required": False},
        {"name": "source", "type": "string", "description": "Source ref (URL or short title) for op=add_evidence.", "required": False},
        {"name": "stance", "type": "string", "description": "supports|contradicts|neutral (default supports).", "required": False, "default": "supports", "enum": ["supports", "contradicts", "neutral"]},
        {"name": "confidence", "type": "integer", "description": "Evidence confidence 0-3 (default 1).", "required": False, "default": 1},
        {"name": "evidence_index", "type": "integer", "description": "1-based evidence row within the question for op=set_stance.", "required": False},
        {"name": "max_questions", "type": "integer", "description": "Question cap (max 20).", "required": False, "default": 8},
        {"name": "max_evidence", "type": "integer", "description": "Evidence cap per question (max 50).", "required": False, "default": 25},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "questions", "type": "list", "description": "Capped [{text, evidence:[...]}] rows.", "required": True},
        {"name": "question_count", "type": "integer", "description": "Number of questions.", "required": True},
        {"name": "evidence_count", "type": "integer", "description": "Total evidence rows across all questions.", "required": False},
        {"name": "conflicts", "type": "list", "description": "Claims with both supporting and contradicting evidence: [{question, claim, supports, contradicts}].", "required": False},
        {"name": "gaps", "type": "list", "description": "Question texts that have no evidence rows.", "required": False},
        {"name": "readiness", "type": "string", "description": "Compact signal: answered/total questions, conflicts=N, gaps=M.", "required": False},
        {"name": "error", "type": "string", "description": "Error on an invalid op/index/empty text.", "required": False},
    ],
    "config_schema": [
        {"name": "max_questions", "type": "integer", "label": "Max Questions", "description": "Maximum questions kept (1-20).", "required": False, "default": 8},
        {"name": "max_evidence", "type": "integer", "label": "Max Evidence", "description": "Maximum evidence rows per question (1-50).", "required": False, "default": 25},
        {"name": "max_text_chars", "type": "integer", "label": "Max Text Chars", "description": "Per question/claim/source text cap (max 500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)
- Class `EvidenceMatrixHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** `questions` (list of `{"text": str, "evidence": [{"claim","source","stance","confidence"}]}`)
  are read from `params`; after each op the handler returns `_update_tabs`
  rewriting this app's own tab params with the new state under the same
  `_tab_label`, so it survives the per-turn context rebuild (same pattern as
  `task_board`/`source_notebook`). Per-agent, per-tab — no shared mutable state.
- **execute(params):** load/seed state; apply `op`:
  - `add_question` → append `{"text, evidence: []}` (reject empty/duplicate text),
  - `add_evidence` → append a row to the 1-based `question_index` (validate
    stance, clamp confidence 0-3, cap text),
  - `set_stance` → update `stance`/`confidence` of the 1-based
    `evidence_index` within a question,
  - `list`/`matrix` → no mutation, compute the view,
  - `clear` → empty state.
  Out-of-range indices / invalid enum / empty text → `success=False, error`,
  state unchanged. Enforce `max_questions` and per-question `max_evidence` caps.
- **Analysis:** `conflicts` = any claim whose evidence has ≥1 `supports` and
  ≥1 `contradicts`; `gaps` = questions with zero evidence; `readiness` =
  `answered/total questions, conflicts=N, gaps=M` where "answered" = question
  has ≥1 evidence row and no conflict.
- **generate_interface:** `interface.build_interface` — header
  `[evidence_matrix] (label)`, a `readiness` line, then a compact
  question×claim preview (`Q1 ... [GAP/CONFLICT]; ✓ claim (src, c2); ✗ claim
  (src, c1)`) via `output.truncate_lines` (cap ~40 lines). Empty hint:
  `execute with {"op": "add_question", "question": "..."}`.
- **get_action_summary:** `evidence_matrix: <op> -> readiness=<...>, conflicts=N, gaps=M`.
- **Safety:** deterministic, in-memory-only (tab state), bounded questions/
  evidence/text, no secrets, no network, no filesystem. No new shared helper
  required.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `evidence_matrix`.
2. `{"open_app": "evidence_matrix", "params": {}}` → READ context: header +
   `readiness 0/0, conflicts=0, gaps=0` + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "evidence_matrix", "action": {"op": "add_question", "question": "Is X true?"}}`
   and a second question → READ: 2 questions, `0/2, gaps=2`.
4. Add evidence to Q1: `{"op": "add_evidence", "question_index": 1, "claim": "X is true", "source": "src-A", "stance": "supports", "confidence": 2}`
   → READ: `1/2, gaps=1`, supported claim shown with source + confidence.
5. Add contradicting evidence to Q1 (`stance: "contradicts"`, `source: "src-B"`)
   → READ: `conflicts=1`, Q1 flagged `[CONFLICT]`, answered count drops to 0.
6. `{"op": "set_stance", "question_index": 1, "evidence_index": 2, "stance": "neutral"}`
   → READ: conflict cleared, Q1 answered again.
7. `{"op": "add_evidence", "question_index": 99, ...}` → READ clean
   `success=False` error, matrix unchanged; `{"op": "matrix"}` → READ compact
   view; `{"op": "clear"}` → READ empty.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single matrix tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the synthesis/decision stage of the research loop beside
`web_search`, `html_to_text` and `source_notebook`, and needs no new shared
dependency. Queue rank: **first in the net queue** — the net queue is fully
built/idle, and a readiness/conflict signal is the missing stop condition for
every research loop, so it unblocks the next tier of composition.
