"""pdf_reader decrypt()/page-tree calls bypass the advertised timeout (#450).

``execute_pdf_reader`` creates one ``deadline`` but wraps only two of the four
potentially-blocking pypdf calls in the local ``_run_bounded`` worker: the
``PdfReader(...)`` constructor and each page's ``extract_text()``. The
intermediate ``reader.decrypt(...)`` (RC4/hash verification over
attacker-controlled /O /U entries) and ``len(reader.pages)`` (page-tree walk)
run unbounded on the harness main thread, so a crafted encrypted PDF well under
the 100 MiB size cap can hold ``timeout_seconds`` indefinitely — freezing both
the agent turn and the human simulator with no bounded error result.

Observation smokes, no wording snapshots: structural facts (the two direct call
sites sit outside ``_run_bounded``, unlike the bounded constructor/text calls)
plus a real handler execute with a spy ``_run_bounded`` that shows only two calls
are bounded while decrypt() and len(pages) run inline. Pinned as a KNOWN
BASELINE so the app-local fix flips these. No app/core/issue edits.
"""

from __future__ import annotations

import inspect
import threading

from app_check import ROOT

from apps.pdf_reader import handler as pdf_handler
from apps.pdf_reader.handler import execute_pdf_reader


def test_decrypt_and_page_count_use_the_bounded_worker() -> None:
    """FIXED (#450): decrypt() and the page-tree walk run through _run_bounded."""
    src = (ROOT / "apps" / "pdf_reader" / "handler.py").read_text(encoding="utf-8")
    lines = inspect.getsource(execute_pdf_reader).splitlines()

    # The bounded lambdas are on the line after ``_run_bounded(``.
    assert "lambda: PdfReader(abs_path)" in src  # constructor bounded
    assert "lambda i=idx: reader.pages[i].extract_text()" in src  # page text bounded
    assert src.count("_run_bounded(") >= 3  # constructor + text + helper def

    assert "lambda: reader.decrypt(password or" in src  # decrypt bounded
    assert "lambda: len(reader.pages)" in src  # page-tree walk bounded

    # The helper a fix would route these through already exists locally (#154/#234).
    assert "def _run_bounded(fn, timeout_seconds: float):" in src
    assert callable(pdf_handler._pdf_timeout_result)
    assert pdf_handler._HARD_FILE_BYTES == 100 * 1024 * 1024


def test_execute_runs_decrypt_and_page_tree_in_the_worker(tmp_path) -> None:
    """FIXED (#450): all 4 blocking calls go through the bounded worker."""
    main_thread = threading.current_thread()
    seen = {"decrypt": [], "page_len": [], "bounded": []}

    class _Pages:
        def __len__(self):
            seen["page_len"].append(threading.current_thread())
            return 1

        def __getitem__(self, _idx):
            class _Page:
                def extract_text(self):
                    return "page text"

            return _Page()

    class _Reader:
        is_encrypted = True
        pages = _Pages()

        def decrypt(self, _password):
            seen["decrypt"].append(threading.current_thread())
            return 1

    calls = {"n": 0}

    def spy_bounded(fn, _timeout):
        seen["bounded"].append(fn)
        calls["n"] += 1
        if calls["n"] == 1:  # PdfReader(abs_path)
            return _Reader(), False
        if calls["n"] == 2:  # reader.decrypt(password) — do not run inline
            return 1, False
        if calls["n"] == 3:  # len(reader.pages) — do not run inline
            return 1, False
        return "page text", False  # reader.pages[i].extract_text()

    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")

    original = pdf_handler._run_bounded
    pdf_handler._run_bounded = spy_bounded
    try:
        # Issue #449: the default jail is workspace-only; declare the temp
        # dir explicitly (same deliberate widening a production config sets).
        result = execute_pdf_reader(
            str(pdf),
            password="pw",
            timeout_seconds=1,
            app_config={"fs_allow_roots": [str(tmp_path)]},
        )
    finally:
        pdf_handler._run_bounded = original

    assert result["success"] is True
    assert result["page_count"] == 1

    # decrypt() ran through the bounded worker, not inline on the main thread.
    assert seen["decrypt"] == []
    assert seen["page_len"] == []
    # Constructor + decrypt + page-tree walk + one page text = 4 bounded calls.
    assert len(seen["bounded"]) == 4
