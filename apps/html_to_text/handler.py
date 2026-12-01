from __future__ import annotations

import re
import urllib.parse
from html.parser import HTMLParser
from typing import Optional

from apps._lib.interface import build_interface, join_lines
from apps._lib.output import truncate_text
from core.app.app_manager import AppHandler

_APP_ID = "html_to_text"
_MAX_INPUT_CHARS = 512_000
_DEFAULT_MAX_CHARS = 6000
_MAX_MAX_CHARS = 20_000
_DEFAULT_MAX_LINKS = 40
_MAX_MAX_LINKS = 200
_PREVIEW_CHARS = 1200
_INTERFACE_LINES = 50
_SKIP_TAGS = {"script", "style", "noscript", "nav", "header", "footer", "aside"}
_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "td", "th", "section", "article",
               "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "ul", "ol"}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


class _ExtractParser(HTMLParser):
    """Collect title, visible text and anchor records; drop chrome tags."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[dict] = []
        self._anchor_depth = 0
        self._current_link: Optional[dict] = None

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        if tag in _SKIP_TAGS:
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag == "title":
            self.in_title = True
            return
        if tag == "a":
            href = ""
            for key, value in attrs:
                if (key or "").lower() == "href" and value:
                    href = value.strip()
                    break
            record = {"text": "", "href": href}
            self.links.append(record)
            if self._anchor_depth == 0:
                self._current_link = record
            self._anchor_depth += 1
            return
        if tag in _BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if tag in _SKIP_TAGS:
            if self.skip_depth:
                self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag == "title":
            self.in_title = False
            return
        if tag == "a":
            if self._anchor_depth > 0:
                self._anchor_depth -= 1
            if self._anchor_depth == 0:
                self._current_link = None
            return
        if tag in _BLOCK_TAGS:
            self.text_parts.append(" ")

    def handle_data(self, data):
        if self.skip_depth or not data:
            return
        if self.in_title:
            self.title_parts.append(data)
            return
        self.text_parts.append(data)
        if self._current_link is not None:
            self._current_link["text"] += data


def _dedupe_links(parser: _ExtractParser, source_url: str, include_links: bool) -> list[dict]:
    if not include_links:
        return []
    seen: set[str] = set()
    links: list[dict] = []
    for record in parser.links:
        href = (record.get("href") or "").strip()
        if not href:
            continue
        if href.startswith("#"):
            continue
        try:
            url = urllib.parse.urljoin(source_url, href) if source_url else href
        except Exception:
            continue
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
            continue
        if url in seen:
            continue
        seen.add(url)
        links.append({"text": _collapse(record.get("text", ""))[:200], "url": url})
    return links


def execute_html_to_text(
    html: str,
    source_url: str = "",
    max_chars: int = _DEFAULT_MAX_CHARS,
    max_links: int = _DEFAULT_MAX_LINKS,
    include_links: bool = True,
) -> dict:
    html = html if isinstance(html, str) else ("" if html is None else str(html))
    if not html.strip():
        return {"success": False, "error": "html is required"}

    source_url = (source_url or "").strip()
    max_chars = _coerce_int(max_chars, _DEFAULT_MAX_CHARS, 1, _MAX_MAX_CHARS)
    max_links = _coerce_int(max_links, _DEFAULT_MAX_LINKS, 0, _MAX_MAX_LINKS)

    input_truncated = len(html) > _MAX_INPUT_CHARS
    if input_truncated:
        html = html[:_MAX_INPUT_CHARS]

    parser = _ExtractParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as exc:
        return {"success": False, "error": f"HTML parse failed: {exc}"}

    title = _collapse("".join(parser.title_parts))[:300]
    text = _collapse("".join(parser.text_parts))
    text, text_trunc, char_count = truncate_text(text, max_chars=max_chars)

    all_links = _dedupe_links(parser, source_url, include_links)
    link_count = len(all_links)
    links = all_links[:max_links]
    link_trunc = link_count > max_links
    truncated = bool(input_truncated or text_trunc or link_trunc)

    result = {
        "success": True,
        "title": title,
        "text": text,
        "char_count": char_count,
        "links": links,
        "link_count": link_count,
        "source_url": source_url,
        "truncated": truncated,
    }
    summary = (
        f"html_to_text: {source_url or '(no source)'} -> {char_count} chars, "
        f"{link_count} links"
    )
    result["past_action_summary"] = summary + (" (truncated)" if truncated else "")
    return result


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]


def generate_html_to_text_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    source_url = (result or {}).get("source_url") or params.get("source_url") or ""
    max_links = _coerce_int(params.get("max_links", _DEFAULT_MAX_LINKS),
                            _DEFAULT_MAX_LINKS, 0, _MAX_MAX_LINKS)

    request_lines: list[str] = []
    if source_url:
        # Issue #416: the request echo re-renders every turn — bound what is
        # rendered, not what is executed.
        shown_source, _, _ = truncate_text(source_url, max_chars=200, marker="…")
        request_lines.append(f"  Source: {shown_source}")

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("title"):
            lines.append(f"  Title: {res['title']}")
        lines.append(
            f"  Text: {res.get('char_count', 0)} chars"
            + (" (truncated)" if res.get("truncated") else "")
        )
        lines.append(f"  Links: {res.get('link_count', 0)} (shown {len(res.get('links') or [])})")
        preview, preview_trunc, _ = truncate_text(res.get("text") or "", max_chars=200)
        if preview.strip():
            lines.append("")
            lines.extend("  " + line for line in preview.splitlines())
        if preview_trunc:
            lines.append("  ... (preview truncated)")
        links = res.get("links") or []
        if links:
            lines.append("")
            shown_links = links[:8]
            for index, link in enumerate(shown_links, 1):
                label = (link.get("text") or "").strip() or "(no text)"
                lines.append(f"  [{index}] {label}")
                # Issue #416: link hrefs are attacker-influenced text rendered
                # every turn — bound the rendered line.
                shown_href, _, _ = truncate_text(link.get("url", ""), max_chars=200, marker="…")
                lines.append(f"       {shown_href}")
            if len(links) > len(shown_links):
                lines.append(f"  ... ({len(links) - len(shown_links)} more links in execute result)")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"html": "..."}.',
    )
    return join_lines(_cap_lines(rendered.splitlines()))


class HtmlToTextHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_html_to_text_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        app_config = _app_config_from(params, self)
        source_url = params.get("source_url") or app_config.get("source_url") or ""

        include_links = params.get("include_links", True)
        if isinstance(include_links, str):
            include_links = include_links.strip().lower() not in ("", "0", "false", "no", "off")

        result = execute_html_to_text(
            params.get("html", ""),
            source_url=source_url,
            max_chars=params.get("max_chars", app_config.get("max_chars", _DEFAULT_MAX_CHARS)),
            max_links=params.get("max_links", app_config.get("max_links", _DEFAULT_MAX_LINKS)),
            include_links=bool(include_links),
        )

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            stored["agent_id"] = agent_id
            result["_update_tabs"] = [
                {"app_id": _APP_ID, "tab_label": tab_label,
                 "params": {"result": stored, "agent_id": agent_id}}
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"html_to_text failed: {result.get('error', 'unknown error')}"
        return (
            f"html_to_text: {params.get('source_url', '')} -> "
            f"{result.get('char_count', 0)} chars, {result.get('link_count', 0)} links"
        )
