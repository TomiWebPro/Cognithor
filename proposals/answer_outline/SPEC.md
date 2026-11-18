# Proposal: `answer_outline` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit f056448, net-check #6612 PASS) and merged to main by gate (2026-11-18); live in `apps/answer_outline/`, checked off in `BATCH-QUEUE.md` and listed in README (77 apps). See `proposals/README.md`.

## Purpose (the weakness)
The research loop has an app for every mining and verification step and two for
the last mile: `answer_seed` maps `claim_verdict` rows into `answer_draft`
inputs, and `answer_draft` assembles those rows into prose with inline `[n]`
citations; `answer_review` gates the finished draft. What none of them has is a
**document structure**:

1. **Multi-part questions get a flat wall of prose.** `answer_draft` consumes a
   flat `claims` list and renders a numbered list with `[n]` markers. For a
   question with several parts ("compare X and Y on A, B and C"), the agent
   re-invents the section layout in its own turn on every context rebuild, so
   sections drift, parts get dropped, and a human stepping into the simulator
   sees an unstructured blob instead of a report.
2. **No question → section → evidence map.** `evidence_matrix` tracks research
   questions vs evidence and a readiness signal, but that map dies at the
   draft boundary: `answer_draft` has no notion of a section, so nothing says
   "section B has no supporting claim" or "this claim was never placed in a
   section". The agent discovers omissions only after the answer is shipped.
3. **No per-section hand-off.** Even after settling on a structure, the agent
   retypes `answer_draft` init/add_source/add_claim params for each section
   every turn (VISION.md lens #3 — every wasted token is paid EVERY turn).

`answer_outline` is a per-agent, tab-state **answer structure ledger**: seed a
title and the user's question, define sections (id/title/sub-question), assign
claim ids (from `answer_seed`/`evidence_matrix`) to sections, and render a
capped outline with per-section claim/citation counts, a `gaps` list (sections
with no claim, claims in no section) and a ready-to-paste `answer_draft` param
sketch per section. It is deliberately distinct from `answer_seed` (verdict →
flat draft rows, no sections) and from `answer_draft` (flat rows → prose, no
structure). Tab-state only, read-only on other tabs, bounded, fully
human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "answer_outline",
    "name": "Answer Outline",
    "description": (
        "Per-agent tab-state answer structure ledger: define sections for a "
        "multi-part question, assign claim ids to sections, render a capped "
        "outline with coverage gaps and ready-to-paste answer_draft params. "
        "No filesystem/network I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗂️",
    "parameters": [
        {"name": "op", "type": "string", "description": "init|add_section|assign|unassign|drop|render|list|clear (default render).", "required": False, "default": "render", "enum": ["init", "add_section", "assign", "unassign", "drop", "render", "list", "clear"]},
        {"name": "title", "type": "string", "description": "Answer title (op=init).", "required": False},
        {"name": "question", "type": "string", "description": "The user's multi-part question (op=init).", "required": False},
        {"name": "sections", "type": "list", "description": "Seed [{id,title,question?}] list (op=init).", "required": False},
        {"name": "claims", "type": "list", "description": "Seed [{id,text,source_ids?}] claim rows (op=init); answer_seed shape.", "required": False},
        {"name": "section_id", "type": "string", "description": "Section id for add_section/assign/unassign/drop.", "required": False},
        {"name": "section_title", "type": "string", "description": "Section heading for add_section.", "required": False},
        {"name": "section_question", "type": "string", "description": "Sub-question this section must answer (add_section).", "required": False},
        {"name": "claim_id", "type": "string", "description": "Claim id to assign/unassign to a section.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed.", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied (empty outline is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "title", "type": "string", "description": "Current answer title.", "required": False},
        {"name": "question", "type": "string", "description": "Current question.", "required": False},
        {"name": "section_count", "type": "integer", "description": "Number of sections.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Number of known claim rows.", "required": False},
        {"name": "assigned_count", "type": "integer", "description": "Claims placed in a section.", "required": False},
        {"name": "sections", "type": "list", "description": "Capped [{id,title,question,claim_ids,citation_count}] rows (render/list).", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{kind, id, reason}] rows: empty section or unassigned claim.", "required": False},
        {"name": "coverage_pct", "type": "integer", "description": "Rounded percent of sections with at least one claim (0 when none).", "required": False},
        {"name": "outline", "type": "string", "description": "Capped human-readable outline with per-section counts (render).", "required": False},
        {"name": "draft_params", "type": "string", "description": "Capped JSON array of ready-to-paste answer_draft {op,title,sources,claims} sketches, one per section (render).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sections/claims/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on invalid op, empty id/title, duplicate id or unknown section/claim.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sections", "type": "integer", "label": "Max Sections", "description": "Maximum sections kept (1-12).", "required": False, "default": 6},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claim rows kept (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per title/question/claim char cap (1-500).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `AnswerOutlineHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O, no network.
- **State:** `title`, `question`, `sections` (list of `{id, title, question,
  claim_ids}`) and `claims` (list of `{id, text, source_ids}`) are read from
  `params`; after every mutating op the handler returns `_update_tabs` rewriting
  this app's own tab params with the new state under the same `_tab_label`
  (the `answer_draft`/`task_board` pattern), so the structure survives the
  per-turn context rebuild. Per-agent, per-tab — no shared mutable state, no new
  `#115` module-global.
- **init:** require non-empty `title` and `question`; seed `sections` and
  `claims` from the capped lists; reject duplicate section/claim ids with a
  clean error; char-cap every text field via `output.truncate_text(max_chars)`.
- **add_section:** require non-empty `section_id` + `section_title`; enforce
  `max_sections`, reject duplicate ids; optional sub-question is char-capped.
- **assign / unassign:** require an existing section id and a known claim id;
  a claim belongs to at most one section (assign moves it). Unknown ids →
  clean `success=False` error, state unchanged.
- **drop:** remove a section and unassign its claims; `clear` resets state.
- **render / list:** compute per-section `claim_ids` and `citation_count`
  (sum of resolvable `source_ids` over assigned claims), `assigned_count`,
  `coverage_pct`, and `gaps` — one row for each section with zero claims
  (`kind="empty_section"`) and one for each claim in no section
  (`kind="unassigned_claim"`). Build a capped `outline` string
  (`title`, `question`, numbered sections with sub-question and counts, then
  gap lines) via `interface.build_interface`-style `output.truncate_lines`.
  Build `draft_params`: for each section, a capped JSON sketch
  `{"op":"init","title":<title>,"sources":[...],"claims":[...]}` plus a
  `add_claim` sketch per assigned claim, using only that section's claims and
  their `source_ids` — ready to paste into `answer_draft`, one call per
  section. `success=True` even when gaps exist (gaps are data, not errors).
- **Optional live seed:** when `agent_id` + `tab_label` are given and the
  accepted `apps/_lib/tabs.py::list_open_tabs` helper is available, read only
  allowlisted fields from that tab (`title`/`question`/`section rows`) to seed
  state; the explicit params path remains the primary/offline path. This is
  read-only on other tabs and relies on the already-requested helper in
  `proposals/_lib-requests.md` (gate owns `_lib/`); no *new* shared helper.
- **generate_interface:** `interface.build_interface` — header
  `[answer_outline] (label)`, `Title: ...`, `Coverage: X% (a/b sections)`, the
  capped outline rows, a `Gaps: n` line, and an empty hint:
  `execute with {"op": "init", "title": "...", "question": "...", "sections": [...]}`.
  Cap ~50 lines with `output.truncate_lines`.
- **get_action_summary:** `answer_outline: <op> -> <sections> sections, <gaps> gaps`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  writes to files or other apps, no shell, no network, no secrets; bounded
  sections/claims/chars. No core edits and no new shared helper.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `answer_outline` and
   `answer_draft` (for the hand-off check).
2. `{"open_app": "answer_outline", "params": {}}` → READ header and the "init"
   hint.
3. `{"command": "execute", "app_id": "answer_outline", "action": {"op": "init", "title": "X vs Y", "question": "Compare X and Y on A, B and C", "sections": [{"id":"s1","title":"A","question":"How do they differ on A?"},{"id":"s2","title":"B","question":"On B?"},{"id":"s3","title":"C"}], "claims": [{"id":"c1","text":"X is faster on A","source_ids":["S1"]},{"id":"c2","text":"Y is cheaper on B","source_ids":["S2"]},{"id":"c3","text":"Both support C"}]}}`
   → READ `3 sections`, `Coverage: 0%`, and `Gaps: 6` (3 empty sections + 3
   unassigned claims).
4. `{"op": "assign", "section_id": "s1", "claim_id": "c1"}` and assign `c2`→`s2`
   → READ `Coverage: 67% (2/3)`, section rows with `citation_count=1`, and
   `Gaps: 2` (empty section s3, unassigned claim c3).
5. `{"op": "render"}` → READ the capped `outline` with per-section headings,
   `c1`/`c2` under s1/s2, the s3 gap, and a `draft_params` JSON array with one
   `answer_draft` sketch per section (s1's sketch contains only c1/S1).
6. Paste s2's `draft_params` into `answer_draft` (`init` then `add_claim`) →
   READ the section-scoped draft with its `[n]` citation and no unrelated
   claims.
7. Error paths: `{"op":"assign","section_id":"s9","claim_id":"c1"}` → READ
   clean `success=False`; `{"op":"init","title":"","question":"q"}` → READ
   clean error; duplicate section id → READ clean error.
8. `{"op": "drop", "section_id": "s3"}` → READ 2 sections and claim c3 now
   only in the unassigned gap; `{"op": "clear"}` → READ empty outline.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single outline tab;
   `{"close_tab": "<id>"}` → close it.

## Owning dept: **net**
Rationale: it sits at the research-loop deliverable boundary beside
`answer_seed`, `answer_draft` and `answer_review`, and consumes the claim ids
those apps already emit — no I/O, no new shared helper. Queue rank: **first in
the net queue** — net is fully built/idle (last build `generality_audit`) and
the entire research pipeline stops one step short of a stable structure for
multi-part answers, so this cheap, tab-state-only app removes the last
per-turn re-authoring in research loops. It does not overlap `answer_seed`
(flat claim→draft mapping) or `answer_draft` (flat rows→prose).
