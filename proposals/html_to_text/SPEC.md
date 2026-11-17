# Proposal: `html_to_text` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/html_to_text/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop is `web_search` → `fetch_url` → read → synthesize. Today
`fetch_url` returns raw HTML and renders only a ~1200-char tag-noise preview;
the agent cannot easily read the article body or see the outbound links it
should fetch next, so research loops stall or re-fetch the same URLs.

`html_to_text` is a **pure, offline transformation** (stdlib `html.parser`,
no network I/O) that turns an HTML string into:
1. clean readable text (scripts/styles/nav chrome removed, entities decoded,
   whitespace normalized),
2. a deduplicated list of outbound links (`anchor text` + absolute URL),
3. a short page title.

This gives a research loop a readable page *and* a concrete "next URLs" set,
and it also cleans up `feed_reader`/`http_api` HTML payloads. No secrets, no
writes, bounded output — safe and deterministic.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "html_to_text",
    "name": "HTML to Text",
    "description": "Strip HTML into clean readable text + a deduplicated list of absolute outbound links, for research loops.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📄",
    "parameters": [
        {"name": "html", "type": "string", "description": "Raw HTML input (e.g. fetch_url 'body').", "required": False},
        {"name": "source_url", "type": "string", "description": "Base URL used to absolutize relative links.", "required": False, "default": ""},
        {"name": "max_chars", "type": "integer", "description": "Text character cap (max 20000).", "required": False, "default": 6000},
        {"name": "max_links", "type": "integer", "description": "Outbound link cap (max 200).", "required": False, "default": 40},
        {"name": "include_links", "type": "boolean", "description": "Emit the link list.", "required": False, "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when HTML was parsed.", "required": True},
        {"name": "title", "type": "string", "description": "Page <title> text.", "required": False},
        {"name": "text", "type": "string", "description": "Clean truncated readable text.", "required": False},
        {"name": "char_count", "type": "integer", "description": "Characters of text before truncation.", "required": False},
        {"name": "links", "type": "list", "description": "Deduped [{text, url}] outbound links.", "required": False},
        {"name": "link_count", "type": "integer", "description": "Number of links before cap.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether text or links were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error when no HTML supplied.", "required": False},
    ],
}
```

## Handler plan (`handler.py`)
- Class `HtmlToTextHandler(AppHandler)`; import only `core.app.app_manager.AppHandler`
  and `apps._lib.*` (`interface`, `output`). No cross-app imports, no core edits.
- **Parser:** a stdlib `HTMLParser` subclass that ignores content inside
  `script`, `style`, `noscript`, `nav`, `header`, `footer`, `aside`; captures
  `<title>`; collects anchor `href` + text. Decode entities via `html.unescape`,
  collapse whitespace with `re.sub(r"\s+", " ", ...)`.
- **Links:** absolutize relative `href` with `urllib.parse.urljoin(source_url, href)`
  when a base URL is given; dedupe by URL; skip non-http(s) schemes; cap at
  `max_links`.
- **execute(params):** clamp ints; reject empty `html` (return `success=False`,
  `error`); parse → build result dict; cap `text` with `_lib.output.truncate_text`
  and cap links; include `past_action_summary`. When `_tab_label`/`tab_label`
  is present, return `_update_tabs` rewriting this app's own tab with the stored
  result (same pattern as `fetch_url`) so the interface survives context rebuild.
- **generate_interface(params, tab_label):** use `interface.build_interface` —
  header `[html_to_text] (label)`, source/title/char-count/link-count/truncated,
  a ~1200-char/30-line text preview via `output.truncate_text`, then a numbered
  link list capped to `max_links`. Empty hint: `execute with {"html": "..."}`.
- **get_action_summary:** `html_to_text: <source_url> -> N chars, M links`.
- **Safety:** no network, no filesystem, no secrets; bounded input (cap HTML
  bytes before parse, e.g. 512k) and bounded outputs. Pure CPU, no timeouts needed.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → ensure `html_to_text` installed/enabled.
2. `{"open_app": "html_to_text", "params": {"source_url": "https://example.org"}}`
   → READ context: header + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "html_to_text", "action": {"html": "<html><head><title>Hi</title></head><body><script>noise()</script><p>Hello <b>world</b></p><a href=\"/next\">Next</a></body></html>", "source_url": "https://example.org/page"}}`
4. READ full context: title "Hi", text "Hello world" (no `<b>`/script noise),
   link "Next" → `https://example.org/next` (absolutized). Confirm `truncated=false`.
5. Execute again with a large HTML string → observe `truncated=true`, text/link caps.
6. `{"list_tabs": true}` → confirm `_update_tabs` refreshed the same tab;
   `{"close_tab": "<id>"}` → confirm the protocol close loop.

## Owning dept: **net**
Rationale: it lives in the web/research pipeline beside `fetch_url`, `web_search`,
`feed_reader`, `http_api`, consuming their HTML payloads; it is a pure
transformation with no new shared dependency. Queue rank: **above `feed_reader`
and `http_api`** — it unblocks the core research loop and is referenced by the
other net apps.
