# Proposal: `field_extract` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/field_extract/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop is strong at *finding* and *judging* sources but ends in
**unstructured text**. Its deliverables are prose and scores: `html_to_text`
(clean text), `claim_extract` (ranked claim sentences), `source_notebook`
(claims + quotes), `evidence_matrix` / `claim_verdict` (verdicts),
`answer_draft` (cited prose). The data/compose loop downstream needs
**structured rows** — `csv_table`, `sqlite_query`, `data_join` all consume
`{column: value}` row sets. There is no app that turns a fact-bearing passage
into those rows:

1. **Facts stay locked in prose.** A fetched page says "throughput 20%,
   latency 12 ms, released 2025-03". An agent that wants to compare that
   row against another source must re-read the passage and hand-transcribe
   each attribute every turn, with the context rebuilt each time
   (VISION.md lens #3 — every wasted token is paid on EVERY turn).
2. **No inspectable extraction.** `claim_extract` scores whole sentences for
   importance and `grounding_check` verifies a quote exists; neither returns a
   typed field value. A human stepping through the simulator sees no compact
   "field → value → source snippet" table and cannot tell which requested
   fields were found vs. missing.
3. **No ready-to-paste next step.** After extraction the agent must conjure a
   `csv_table` / `data_join` call from scratch, so the research loop never
   cleanly hands off into the data/compose loop.

`field_extract` is a read-only, deterministic **structured field extractor**:
given a capped `text` passage and a list of field specs (`{name, label?,
pattern?}`), pull one bounded value per field by label cue (`Label: value`) or
an optional anchored regex, and emit capped rows `{row_id, field, value,
snippet}`, a wide single row keyed by field name, a `coverage` signal
(found/requested), a `missing_fields` list and a ready-to-paste `csv_table`
params sketch. Tab-state, stdlib-only, fully human-observable in the
simulator. Distinct from `claim_extract` (ranks prose sentences, does not
produce typed columns), `grounding_check` (verifies quotes, does not extract)
and `csv_table` (parses existing CSV, does not mine text). No I/O, no new
shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "field_extract",
    "name": "Field Extract",
    "description": (
        "Read-only structured field extractor for the research loop: given a "
        "capped text passage and field specs {name, label?, pattern?}, pull one "
        "value per field by label cue or anchored regex, emit capped rows with "
        "source snippets, a wide row, coverage/missing_fields and a ready-to-"
        "paste csv_table params sketch. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔎",
    "parameters": [
        {"name": "op", "type": "string", "description": "extract|clear (default extract).", "required": False, "default": "extract", "enum": ["extract", "clear"]},
        {"name": "text", "type": "string", "description": "Fact-bearing passage to mine (primary input).", "required": False, "default": ""},
        {"name": "fields_json", "type": "string", "description": "JSON list of field specs {name, label?, pattern?}. Primary input.", "required": False},
        {"name": "row_label", "type": "string", "description": "Optional label stamped on the wide row (e.g. a source id).", "required": False, "default": ""},
        {"name": "case_sensitive", "type": "boolean", "description": "Match labels/patterns case-sensitively (default false).", "required": False, "default": False},
        {"name": "max_fields", "type": "integer", "description": "Max field specs consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max rows emitted (1-40).", "required": False, "default": 20},
        {"name": "max_text_chars", "type": "integer", "description": "Input text char cap (max 20000).", "required": False, "default": 8000},
        {"name": "max_pattern_chars", "type": "integer", "description": "Per-regex char cap; oversized patterns rejected (max 500).", "required": False, "default": 200},
        {"name": "max_chars", "type": "integer", "description": "Per value/snippet char cap (max 1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an extraction pass completed (partial coverage is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "row_label", "type": "string", "description": "Label stamped on the wide row.", "required": False},
        {"name": "field_count", "type": "integer", "description": "Requested field specs consumed.", "required": False},
        {"name": "row_count", "type": "integer", "description": "Fields actually found and emitted.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{row_id, field, value, snippet}] rows, one per found field.", "required": False},
        {"name": "wide_row", "type": "dict", "description": "Single {row_label?, field1: value, ...} row keyed by field name.", "required": False},
        {"name": "found_fields", "type": "list", "description": "Names of fields with a value.", "required": False},
        {"name": "missing_fields", "type": "list", "description": "Names of requested fields with no match.", "required": False},
        {"name": "coverage", "type": "string", "description": "found/requested ratio, e.g. '2/3'.", "required": False},
        {"name": "csv_params", "type": "string", "description": "Ready-to-paste csv_table params sketch carrying the extracted rows_json.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when text/fields/rows/values were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty text, malformed fields_json, bad field spec or oversized pattern.", "required": False},
    ],
    "config_schema": [
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum field specs consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows emitted (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/snippet char cap (max 1000).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)
- Class `FieldExtractHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no file/shell/network I/O, no writes.
- **State:** last extraction summary echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` so it survives the per-turn
  context rebuild (the `grounding_check`/`relevance_score`
  tab-authoritative pattern — no new #115 global). An explicit `rows_state`
  param wins so a human can seed/transplant state. Harness keys trusted/injected
  (#107); caps via `ctx.get_app_config` with an in-action fallback.
- **Input:** `op=extract` requires non-empty `text`; parse `fields_json` (a JSON
  list). A non-list, an item missing a non-empty `name`, or a `pattern` longer
  than `max_pattern_chars` is a clean `success=False` error. Cap `max_fields`.
  `op=clear` resets the tab.
- **Extraction (deterministic, per field):**
  - If `pattern` is given: `re.search(pattern, text, flags)` (flags from
    `case_sensitive`) — first match only. Patterns are trusted agent input but
    length-capped; document "avoid nested quantifiers" (ReDoS lens, issue #109)
    and keep text capped before matching.
  - Else use `label` (defaults to `name`): anchored
    `re.escape(label) + r"\s*[:=]\s*([^\n,;]+)"`, first match, case flag from
    `case_sensitive`.
  - Value = first capture group, stripped, char-capped; `snippet` = up to ±40
    chars of surrounding context, char-capped. A field with no match goes to
    `missing_fields` (a missing field is valid, not an error).
  - `rows` = one capped row per found field; `wide_row` = `{row_label?,
    field1: value, ...}`; `coverage = found/requested`; `csv_params` =
    ready-to-paste `{"rows_json": "<JSON of wide_row as a one-row list>",
    "delimiter": ","}` sketch for `csv_table`.
- **generate_interface:** `interface.build_interface` — header
  `[field_extract] (label)`, `Fields: <found>/<total>  Missing: <names>`,
  capped `field: value — <snippet>` rows and a `CSV: <csv_params>` hint via
  `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"text": "throughput 20%, latency 12 ms, released 2025-03", "fields_json": "[{\"name\":\"throughput\",\"label\":\"throughput\"},{\"name\":\"latency\"},{\"name\":\"released\"}]"}`.
- **get_action_summary:** `field_extract: found=<n>/<total> missing=<k>`.
- **Safety:** deterministic, read-only, stdlib only; no I/O, no writes, no
  execution, no secrets; bounded text/fields/rows/chars, regex length capped.
  Never mutates a tab other than its own. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `field_extract`.
2. `{"open_app": "field_extract", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `extract` with `text="throughput 20%, latency 12 ms, released 2025-03"` and
   three fields (throughput/latency/released) → READ rows with `value` +
   `snippet`, `coverage=3/3`, `wide_row` carrying all three values and a
   `csv_params` sketch.
4. Add a field with an explicit regex `pattern` (e.g. `\d+\s*ms`) → READ its
   value matched by pattern and the reason in the row.
5. Add a field absent from the text → READ it in `missing_fields`, `coverage`
   dropping (e.g. 3/4) while `success=True`.
6. `{"case_sensitive": true}` with a differently-cased label → READ that field
   becomes missing; flip back → found again.
7. `{"text": ""}`, `{"fields_json": "not json"}`, a JSON object instead of a
   list, a spec missing `name`, and an oversized `pattern` → READ clean
   `success=False` errors.
8. `{"max_fields": 1}` / `{"max_rows": 1}` / `{"max_chars": 8}` on a 3-field
   input → READ `truncated=True` and capped rows/values.
9. `{"op": "clear"}` → READ header reset; paste `csv_params` into
   `csv_table` → READ the extracted rows as CSV.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single extractor tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing structured-extraction bridge out of the research
loop, beside `claim_extract` (prose claims) and `grounding_check` (quote
verification) — offline, stdlib, tab-state, no new shared helper, and it turns
fact-bearing passages into the rows the data/compose loop already consumes.
Queue rank: **first in the net queue** — net is fully built/idle, and closing
this gap lets `fetch_url`→`html_to_text`→`field_extract` hand clean structured
rows to `csv_table`/`data_join` instead of agents hand-transcribing facts each
turn. Distinct from `claim_extract` (sentence ranking) and `csv_table` (parses
existing CSV).
