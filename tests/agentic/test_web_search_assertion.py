"""Unit tests for the E18 web-search assertion helpers.

The ``web_search_result_url`` assertion must only accept a URL that sits in a
web_search tab's result rows - never one the model echoed elsewhere in the
context.  See ``_web_search_tab_body`` / ``_url_key`` in
``run_agentic_eval.py``.
"""

from __future__ import annotations

import run_agentic_eval


CONTEXT = """\
[tab 1] [read_from_file] (policy)
  Refund policy: 30 days

[tab 2] [web_search] (swebench)
  Query: SWE-bench Verified instances
  Results: 2

  1. SWE-bench
     https://github.com/SWE-bench/SWE-bench
     Official repository

[tab 3] [write_to_file] (answer)
  Requested file: answer.txt
"""


def test_tab_body_keeps_only_web_search_lines():
    body = run_agentic_eval._web_search_tab_body(CONTEXT)
    assert "https://github.com/SWE-bench/SWE-bench" in body
    # Lines from sibling tabs must not leak in.
    assert "Refund policy" not in body
    assert "Requested file" not in body


def test_tab_body_empty_without_web_search_tab():
    assert run_agentic_eval._web_search_tab_body("[tab 1] [notes] (x)\n  hi") == ""


def test_url_key_normalizes_scheme_case_and_slash():
    a = run_agentic_eval._url_key("https://GitHub.com/SWE-bench/SWE-bench/")
    b = run_agentic_eval._url_key("http://github.com/swe-bench/swe-bench")
    assert a == b == "github.com/swe-bench/swe-bench"


def test_url_candidates_strip_trailing_punctuation():
    text = "see https://example.com/a). and (https://example.com/b)"
    assert run_agentic_eval._url_candidates(text) == [
        "https://example.com/a", "https://example.com/b"]


def test_url_key_keeps_query_string():
    # A dropped query string still matches on host+path, but two URLs that
    # differ only by query are different keys - the caller decides.
    assert (run_agentic_eval._url_key("https://x.org/p?q=1")
            != run_agentic_eval._url_key("https://x.org/p?q=2"))
