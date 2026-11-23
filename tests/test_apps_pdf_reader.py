"""pdf_reader: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, extract page text from a tiny inline PDF, and confirm the result flows
back through _dispatch exactly as a human would drive `python main.py -s`.
No external fixture files — the PDF is built as bytes in the test.
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services

_MARKER = "Hello PDF World"


def _make_tiny_pdf(text: str) -> bytes:
    """Build a minimal one-page PDF with a text content stream (no deps/file)."""
    content = f"BT /F1 18 Tf 72 700 Td ({text}) Tj ET\n".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode()
    return bytes(out)


def test_manifest_valid() -> None:
    assert check_manifest("pdf_reader") == []


def test_open_execute_and_extracts_text(tmp_path: Path) -> None:
    pdf = tmp_path / "tiny.pdf"
    pdf.write_bytes(_make_tiny_pdf(_MARKER))

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "pdf_reader")

        # open a tab (protocol loop step) — observe status/app_id only; the
        # interface shows "Not executed yet" until execute runs.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "pdf_reader",
            "params": {"filePath": str(pdf)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "pdf_reader"

        # real execute through the simulator path
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "pdf_reader",
            "action": {"filePath": str(pdf)},
        }), "execute")
        assert executed["success"] is True
        assert executed["page_count"] == 1
        assert executed["page"] == 1
        assert executed["chars"] > 0
        assert executed["encrypted"] is False
        assert _MARKER in executed["text"]
    finally:
        stop_services(services)


def test_missing_file_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "pdf_reader")
        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "pdf_reader",
            "action": {"filePath": str(tmp_path / "does-not-exist.pdf")},
        }), "execute")
        assert executed["success"] is False
        assert "error" in executed
    finally:
        stop_services(services)
