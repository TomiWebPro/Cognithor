from __future__ import annotations

import os
import re
import threading
import time
from typing import Optional

from apps._lib.interface import build_interface, tab_result
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, finalize_interface
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover - dependency missing in a bare install
    PdfReader = None  # type: ignore[assignment]

_DEFAULT_PAGE = 1
_DEFAULT_MAX_PAGES = 5
_HARD_MAX_PAGES = 50
_DEFAULT_MAX_CHARS = 12000
_HARD_MAX_CHARS = 40000
_DEFAULT_TIMEOUT = 10
_HARD_TIMEOUT = 60
# Reject files larger than this before PdfReader parses them. pypdf reads and
# indexes the whole file in its constructor, which no cooperative deadline can
# interrupt (#154).
_HARD_FILE_BYTES = 100 * 1024 * 1024
_INTERFACE_LINES = 48
_PREVIEW_CHARS = 6000

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BLANKS_RE = re.compile(r"\n{3,}")


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


# A timed-out worker is abandoned, not cancelled: it keeps its closure, the
# PdfReader/PIL object graph and its file handle alive until it finishes. Left
# uncapped, repeated slow calls grow threads and memory without limit (#234).
# Cap the number of live workers per app and release the slot in the worker's
# finally, so a saturated app reports "sandbox busy" honestly instead of
# spawning yet another abandoned worker.
_MAX_OUTSTANDING_WORKERS = 2
_worker_lock = threading.Lock()
_outstanding_workers = 0


class _SandboxBusy(Exception):
    """Raised when every bounded worker slot is held by abandoned work."""


def _run_bounded(fn, timeout_seconds: float):
    """Run ``fn`` in a bounded daemon worker, wait at most ``timeout_seconds``.

    Returns ``(value, False)`` on completion, ``(None, True)`` on timeout, and
    raises ``_SandboxBusy`` when all slots are occupied (#234). Exceptions from
    ``fn`` are re-raised here so callers keep their existing error handling
    (#154). A timed-out worker is abandoned (its ``finally`` may never run),
    so the slot is reclaimed here on the timeout path too — otherwise two
    slow calls brick the app with permanent "sandbox busy" (#543).
    """
    global _outstanding_workers
    if timeout_seconds <= 0:
        return None, True
    with _worker_lock:
        if _outstanding_workers >= _MAX_OUTSTANDING_WORKERS:
            raise _SandboxBusy("sandbox busy")
        _outstanding_workers += 1
    state: dict = {}

    def worker():
        global _outstanding_workers
        try:
            state["value"] = fn()
        except Exception as exc:
            state["error"] = exc
        finally:
            with _worker_lock:
                _outstanding_workers -= 1

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    thread.join(timeout=timeout_seconds)
    if thread.is_alive():
        with _worker_lock:
            _outstanding_workers -= 1
        return None, True
    if "error" in state:
        raise state["error"]
    return state.get("value"), False


def _pdf_busy_result(abs_path: str) -> dict:
    """Observable, bounded result when all worker slots are occupied (#234)."""
    return {
        "success": False,
        "error": "sandbox busy",
        "path": abs_path,
        "sandbox_busy": True,
        "past_action_summary": (
            f"PDF read busy on {os.path.basename(abs_path)} (worker slots full)"
        ),
    }


def _pdf_timeout_result(abs_path: str, timeout_seconds: int, detail: str) -> dict:
    return {
        "success": False,
        "error": f"PDF read timed out after {timeout_seconds}s: {detail}",
        "path": abs_path,
        "timeout_exceeded": True,
        "past_action_summary": (
            f"PDF read timed out after {timeout_seconds}s on {os.path.basename(abs_path)}"
        ),
    }


def _sanitize_text(value) -> str:
    """Turn arbitrary extracted bytes/str into plain tab-readable text."""
    if value is None:
        return ""
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", errors="replace")
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text = _BLANKS_RE.sub("\n\n", text)
    return text.strip()


def execute_pdf_reader(
    file_path: str,
    page: int = _DEFAULT_PAGE,
    extract_all: bool = False,
    max_pages: int = _DEFAULT_MAX_PAGES,
    max_chars: int = _DEFAULT_MAX_CHARS,
    password: str = "",
    timeout_seconds: int = _DEFAULT_TIMEOUT,
    agent_id: Optional[str] = None,
    app_config: Optional[dict] = None,
) -> dict:
    if not file_path or not str(file_path).strip():
        return {"success": False, "error": "filePath is required"}

    if PdfReader is None:
        return {"success": False, "error": "pypdf is not available in this environment. Install cognithor[media]."}

    max_pages = _clamp_int(max_pages, _DEFAULT_MAX_PAGES, 1, _HARD_MAX_PAGES)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    page = _clamp_int(page, _DEFAULT_PAGE, 1, 1_000_000)

    try:
        abs_path = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            must_exist=True,
            expect="file",
        )
    except Exception as e:
        return path_error_result(e, file_path)

    # Budget starts at the first byte we touch, not after parsing: PdfReader()
    # parses the entire file before any page-level deadline existed (#154).
    deadline = time.monotonic() + timeout_seconds

    try:
        file_size = os.path.getsize(abs_path)
    except OSError:
        file_size = 0
    if file_size > _HARD_FILE_BYTES:
        return {
            "success": False,
            "error": (
                f"PDF file size ({file_size} bytes) exceeds the "
                f"{_HARD_FILE_BYTES} byte safety cap"
            ),
            "path": abs_path,
            "size_bytes": file_size,
            "too_large": True,
            "past_action_summary": (
                f"Rejected oversized PDF {os.path.basename(abs_path)} ({file_size} bytes)"
            ),
        }

    try:
        reader, timed_out = _run_bounded(
            lambda: PdfReader(abs_path), deadline - time.monotonic()
        )
    except _SandboxBusy:
        return _pdf_busy_result(abs_path)
    except Exception as e:
        return {"success": False, "error": f"Could not open PDF: {e}", "path": abs_path}
    if timed_out:
        return _pdf_timeout_result(abs_path, timeout_seconds, "parsing the PDF file")

    encrypted = bool(getattr(reader, "is_encrypted", False))
    if encrypted:
        # Issue #450: decrypt() verifies attacker-controlled entries and can
        # block past the deadline — route it through the bounded worker like
        # the constructor and extract_text().
        try:
            decrypted, timed_out = _run_bounded(
                lambda: reader.decrypt(password or ""),
                deadline - time.monotonic(),
            )
        except _SandboxBusy:
            return _pdf_busy_result(abs_path)
        except Exception as e:
            return {
                "success": False,
                "error": f"Decryption failed: {e}",
                "path": abs_path,
                "encrypted": True,
            }
        if timed_out:
            return _pdf_timeout_result(abs_path, timeout_seconds, "decrypting the PDF")
        try:
            decrypted_ok = bool(decrypted)
        except Exception as e:
            return {
                "success": False,
                "error": f"Decryption failed: {e}",
                "path": abs_path,
                "encrypted": True,
            }
        if not decrypted_ok:
            return {
                "success": False,
                "error": "PDF is encrypted; provide the correct password",
                "path": abs_path,
                "encrypted": True,
            }

    try:
        page_count, timed_out = _run_bounded(
            lambda: len(reader.pages), deadline - time.monotonic()
        )
    except _SandboxBusy:
        return _pdf_busy_result(abs_path)
    except Exception as e:
        return {"success": False, "error": f"Could not read pages: {e}", "path": abs_path}
    if timed_out:
        return _pdf_timeout_result(abs_path, timeout_seconds, "walking the PDF page tree")

    if page_count < 1:
        return {
            "success": False,
            "error": "PDF has no pages",
            "path": abs_path,
            "page_count": 0,
            "encrypted": encrypted,
        }

    start = min(page, page_count) - 1
    truncated = False
    timeout_exceeded = False
    pages: list[dict] = []
    chunks: list[str] = []
    used = 0

    indices = list(range(start, min(page_count, start + (max_pages if extract_all else 1))))
    for idx in indices:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            timeout_exceeded = True
            truncated = True
            break
        try:
            # A single page's extract_text() is itself unbounded; bound the
            # call, not just the gap between pages (#154).
            raw, timed_out = _run_bounded(
                lambda i=idx: reader.pages[i].extract_text(), remaining
            )
        except _SandboxBusy:
            return _pdf_busy_result(abs_path)
        except Exception as e:
            raw = f"[text extraction error on page {idx + 1}: {e}]"
            truncated = True
        else:
            if timed_out:
                return _pdf_timeout_result(
                    abs_path, timeout_seconds, f"extracting text on page {idx + 1}"
                )
        text = _sanitize_text(raw)
        remaining = max_chars - used
        if remaining <= 0:
            truncated = True
            break
        if len(text) > remaining:
            text = truncate_text(text, max_chars=remaining)[0]
            truncated = True
        used += len(text)
        pages.append({"page": idx + 1, "text": text})
        chunks.append(f"--- page {idx + 1} ---\n{text}" if extract_all or len(indices) > 1 else text)

    combined = "\n\n".join(chunks)
    result: dict = {
        "success": True,
        "path": abs_path,
        "page_count": page_count,
        "page": pages[0]["page"] if pages else start + 1,
        "text": combined,
        "chars": len(combined),
        "truncated": truncated,
        "encrypted": encrypted,
    }
    if extract_all:
        result["pages"] = pages
    if timeout_exceeded:
        result["timeout_exceeded"] = True
        result["past_action_summary"] = (
            f"PDF read timed out after {timeout_seconds}s on {os.path.basename(abs_path)}"
        )
    else:
        label = f"{len(pages)} page(s)" if extract_all else f"page {pages[0]['page']}/{page_count}"
        result["past_action_summary"] = mark_truncated(
            f"Read {label} of {os.path.basename(abs_path)} ({len(combined)} chars)",
            truncated
        )
    return result


def generate_pdf_reader_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)

    agent = params.get("agent_id") or ""
    requested = params.get("filePath", "")
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if requested:
        # Issue #494: cap the display; execute keeps the full value.
        request_lines.append(f"  Requested file: {truncate_text(str(requested), max_chars=200, marker='...')[0]}")
    if params.get("extractAll"):
        request_lines.append(
            f"  Mode: all pages (max {params.get('maxPages', _DEFAULT_MAX_PAGES)})"
        )
    else:
        request_lines.append(f"  Mode: page {params.get('page', _DEFAULT_PAGE)}")

    def success_lines(res: dict):
        lines = [
            f"  File: {res.get('path', requested)}",
            f"  Pages: {res.get('page_count', '?')}"
            + (f"  (read {len(res.get('pages', []))})" if res.get("pages") else f"  (page {res.get('page', '?')})"),
            f"  Encrypted: {bool(res.get('encrypted'))}",
            f"  Chars: {res.get('chars', 0)}"
            + ("  (truncated)" if res.get("truncated") else ""),
        ]
        if res.get("timeout_exceeded"):
            lines.append("  Note: soft timeout reached before all pages were read")
        body = truncate_text(res.get("text", ""), max_chars=1200)[0]
        if body:
            lines.append("")
            lines.append("  Text preview:")
            for line in body.splitlines()[:8]:
                lines.append(f"  {line}")
        else:
            lines.append("  Text preview: (empty)")
        return lines

    text = build_interface(
        "pdf_reader",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"filePath": "/path/to/file.pdf"}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    out = finalize_interface(out, was_truncated)
    return out


class PdfReaderHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_pdf_reader_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_pdf_reader(
            params.get("filePath", ""),
            page=params.get("page", _DEFAULT_PAGE),
            extract_all=bool(params.get("extractAll", False)),
            max_pages=params.get("maxPages", _DEFAULT_MAX_PAGES),
            max_chars=params.get("maxChars", _DEFAULT_MAX_CHARS),
            password=params.get("password", "") or "",
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=params.get("agent_id"),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": "pdf_reader",
                    "tab_label": tab_label,
                    "params": {"result": stored},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "Read PDF"
        return f"pdf_reader failed: {result.get('error', 'unknown error')}"
