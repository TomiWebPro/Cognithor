# Contribution: keywords from the compressed desk

Working name: `desk_keywords`. An app, not a change to compaction.

Repo: https://github.com/TomiWebPro/Cognithor

## The hole

Every turn `get_agent_context` rebuilds the desk from open-tab text. If that text exceeds the char budget (default 32_000, or `context_window * 4`), `_compact_tab_section` in `core/app/app_manager.py` keeps the header and replaces the body with:

```text
[compacted: N chars hidden]
```

If headers alone still overflow, whole tabs disappear behind `[+N tabs hidden by context budget — reopen to view]`. Stored `interface_text` is not rewritten. The model only sees the marker.

What is lost is not "a summary." It is the exact words. `memory_search` recalls a note only when every whitespace-separated term in the query appears in that note (`apps/memory_search/handler.py`, AND match). A paraphrase ("the encryption setting") does not find `sqlcipher`. Once the body is hidden, the model also cannot form that query, because the terms are no longer on the desk.

Notes make this worse if they are saved as prose. A note title is capped at 120 characters (`_NOTE_TITLE_MAX_CHARS`). Up to 25 note tabs render every turn, and note bodies are themselves eligible for compaction. A long retelling costs the budget and still misses later AND searches.

## What to extract

Read the stored tab text, not the prompt the model sees. `list_open_tabs(..., include_interface=True)` still returns the full render after the prompt has been compacted (`AppHandlerContext.list_open_tabs`). The words survive in storage. The app's job is to pull a few of them out and put them back on the desk in a form small enough to survive the next budget.

A term is worth keeping when all of these hold:

1. It is not a stopword and not interface boilerplate (`success`, `truncated`, `chars`, `params`, `result`, `tab`). `relevance_score` already drops a fixed stopword set; this app needs a second set for Cognithor's own chrome, or frequent words will win.
2. It is distinctive. Shared across two or more tabs means it is the task. A one-off identifier (path, symbol, id, number) is kept even if it appears once, because that is what an AND search needs and what frequency ranking would drop.
3. It is stable. The same string must appear in the note and in a later query. Do not stem or paraphrase.

Cap the reused query at 4–6 terms. `memory_search` fails closed: one extra term and the note is invisible. Also emit the terms one at a time so a miss can drop a term (`query_reformer` already has `drop_term`, but the bank has to come from somewhere).

## How reuse saves

One extraction, three uses. The app tab stays small, so it is the thing that remains when fat tabs compact.

- **On the desk.** The rendered card is a few lines: per-tab keys, the desk-level set, and nothing else. That is the compressed context the model can still read.
- **As the save.** The note title is the joined keys (inside the 120-character cap). The body is one line per tab: keys, app id, tab id, and a path if the tab had one. The full body stays in the stored tab or the file. The note is a key, not a copy. `memory_search` can hit it after the desk is wiped.
- **As the lookup.** The same string is the `memory_search` query, and the same terms feed `code_grep`, `file_search`, or `web_search` without re-reading the hidden body.

`context_audit` can then close the fat tabs. It already estimates reclaimable chars. It does not know which words must be copied out first. This app is that step.

## Shape

Extension-only: `apps/desk_keywords/manifest.py` + `handler.py`. Stdlib, read-only, no network. Read tabs through `list_open_tabs` with a char cap per tab and a tab cap. Emit:

- `rows`: `{tab_id, app_id, label, keys}`
- `desk_keys`: the reused set
- `memory_query`: the 4–6 term string
- `note_sketch`: `{title, content}` ready to paste into the notes command

Do not write the note inside the app. Saving stays the model's action, so a human can see the keys in the simulator before anything is stored. Do not change `_compact_tab_section` in the first pass. Putting keys inside the marker would be a core change, and the stored text is already readable from an app.

## What this does not do

If the model never runs the app and never writes the note, recall still fails. The contribution makes the save that does happen retrievable, and leaves a name for what compaction hid. It is not a memory the agent did not write. That gap is rakho, and it stays in `integrations/`.
