from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Optional

from core.app.app_manager import AppHandler

_DEFAULT_MAX_RESULTS = 5
_MAX_MAX_RESULTS = 10
_DEFAULT_TIMEOUT = 10
_MAX_TIMEOUT = 30
_MAX_BODY_BYTES = 262144
_USER_AGENT = "Cognithor/1.0 (+web_search)"
_SEARCH_URL = "https://lite.duckduckgo.com/lite/"


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _extract_uddg(href: str) -> str:
    if not href:
        return ""
    href = html.unescape(href.strip())
    if href.startswith("//"):
        href = "https:" + href
    try:
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return qs["uddg"][0]
    except Exception:
        pass
    return href


def _clean_text(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


class _DDGLiteResultsParser(HTMLParser):
    def __init__(self, max_results: int):
        super().__init__()
        self.max_results = max_results
        self.results = []
        self._in_link = False
        self._in_snippet = False
        self._text_buf = []
        self._cur = None

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        classes = (attrs_dict.get("class") or "").split()
        if tag == "a" and "result-link" in classes:
            if len(self.results) >= self.max_results:
                return
            self._in_link = True
            self._text_buf = []
            self._cur = {"title": "", "url": _extract_uddg(attrs_dict.get("href", "")), "snippet": ""}
            return
        if tag == "td" and "result-snippet" in classes:
            self._in_snippet = True
            self._text_buf = []
            if self._cur is None and self.results and self.results[-1].get("snippet") == "":
                # attach to previous result if link was already finalized
                self._cur = self.results[-1]
            return

    def handle_endtag(self, tag):
        if tag == "a" and self._in_link:
            self._in_link = False
            if self._cur is not None:
                self._cur["title"] = _clean_text("".join(self._text_buf))
                # add placeholder; snippet may come in following td
                if len(self.results) < self.max_results and self._cur not in self.results:
                    self.results.append(self._cur)
            self._text_buf = []
            # keep _cur for possible snippet attachment in same block
            return
        if tag == "td" and self._in_snippet:
            self._in_snippet = False
            if self._cur is not None:
                self._cur["snippet"] = _clean_text("".join(self._text_buf))
            self._text_buf = []
            self._cur = None

    def handle_data(self, data):
        if self._in_link or self._in_snippet:
            self._text_buf.append(data)


def execute_web_search(query: str, max_results: int = _DEFAULT_MAX_RESULTS, timeout_seconds: int = _DEFAULT_TIMEOUT) -> dict:
    query = (query or "").strip()
    if not query:
        return {"success": False, "error": "query is required"}

    max_results = _clamp_int(max_results, _DEFAULT_MAX_RESULTS, 1, _MAX_MAX_RESULTS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _MAX_TIMEOUT)

    data = urllib.parse.urlencode({"q": query}).encode("utf-8")
    req = urllib.request.Request(
        _SEARCH_URL,
        data=data,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            raw = resp.read(_MAX_BODY_BYTES + 1)
            read_truncated = len(raw) > _MAX_BODY_BYTES
            if read_truncated:
                raw = raw[:_MAX_BODY_BYTES]
            charset = resp.headers.get_content_charset() or "utf-8"
        if status < 200 or status >= 300:
            return {
                "success": False,
                "query": query,
                "error": f"Search request failed with HTTP {status}",
                "status": status,
                "past_action_summary": f"Web search failed for '{query}' (HTTP {status})",
            }
        try:
            body = raw.decode(charset, errors="replace")
        except LookupError:
            body = raw.decode("utf-8", errors="replace")

        parser = _DDGLiteResultsParser(max_results=max_results)
        parser.feed(body)
        results = [r for r in parser.results if r.get("title") or r.get("url")][:max_results]

        # Fallback regex if parser finds nothing (markup variations)
        if not results:
            for m in re.finditer(r'<a[^>]+class="[^"]*result-link[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)</tr>', body, re.I | re.S):
                if len(results) >= max_results:
                    break
                href, title_html, tail = m.group(1), m.group(2), m.group(3)
                sn_m = re.search(r'class="[^"]*result-snippet[^"]*"[^>]*>(.*?)</td>', tail, re.I | re.S)
                snippet = _clean_text(sn_m.group(1)) if sn_m else ""
                results.append({
                    "title": _clean_text(title_html),
                    "url": _extract_uddg(href),
                    "snippet": snippet,
                })

        truncated = read_truncated or len(parser.results) > max_results
        out = {
            "success": True,
            "query": query,
            "results": results,
            "result_count": len(results),
            "truncated": bool(truncated),
            "source": "duckduckgo_lite",
        }
        out["past_action_summary"] = f"Web search '{query}' -> {len(results)} result" + ("s" if len(results) != 1 else "")
        return out
    except Exception as e:
        return {
            "success": False,
            "query": query,
            "error": str(e),
            "past_action_summary": f"Web search failed for '{query}'",
        }


def generate_web_search_interface(params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None) -> str:
    label = f" ({tab_label})" if tab_label else ""
    lines = [f"[web_search]{label}", "  Status: Open", ""]

    if result is None:
        result = params.get("result") or params.get("last_result")

    query = params.get("query") or (result or {}).get("query") or ""
    if query:
        lines.append(f"  Query: {query}")
        lines.append(f"  Max results: {params.get('max_results', _DEFAULT_MAX_RESULTS)}")

    if result and result.get("success"):
        if not query:
            lines.append(f"  Query: {result.get('query', '')}")
        lines.append(f"  Results: {result.get('result_count', 0)}")
        if result.get("truncated"):
            lines.append("  (results truncated)")
        lines.append("")
        results = result.get("results", [])
        for i, r in enumerate(results[:10], 1):
            title = r.get("title") or "(no title)"
            url = r.get("url") or ""
            snippet = r.get("snippet") or ""
            lines.append(f"  {i}. {title}")
            if url:
                lines.append(f"     {url}")
            if snippet:
                sn = snippet if len(snippet) <= 240 else snippet[:240] + "..."
                lines.append(f"     {sn}")
        if not results:
            lines.append("  No results found.")
    elif result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
    else:
        lines.append("  Not executed yet. Run execute with {\"query\": \"...\"}.")

    return "\n".join(lines)


class WebSearchHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_web_search_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_web_search(
            params.get("query", ""),
            max_results=params.get("max_results", _DEFAULT_MAX_RESULTS),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": "web_search",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or f"Web search '{params.get('query', '')}'"
        return f"Web search failed: {result.get('error', 'unknown error')}"
