"""pdf_reader: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real PDF extraction, and confirm results flow back through
_dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _make_tiny_pdf(text: bytes = b"Hello PDF World") -> bytes:
    """Build a minimal single-page PDF with one text run, inline (no fixtures)."""
    content = b"BT /F1 14 Tf 40 700 Td (" + text + b") Tj ET\n"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 800] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"endstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1)
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objs) + 1,
        xref,
    )
    return bytes(out)


def test_manifest_valid() -> None:
    assert check_manifest("pdf_reader") == []


def test_open_and_execute() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        pdf = tmp / "note.pdf"
        pdf.write_bytes(_make_tiny_pdf())

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "pdf_reader")

            # open a tab (protocol loop step). Open only reports opened/app_id;
            # extracted text appears on the execute result, not here.
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "pdf_reader",
                "params": {"filePath": str(pdf)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "pdf_reader"

            # real extraction through the simulator path
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "pdf_reader",
                "action": {"filePath": str(pdf)},
            }), "execute")
            assert executed["success"] is True
            assert executed["page_count"] == 1
            assert executed["chars"] > 0
            assert "Hello PDF World" in executed["text"]
        finally:
            stop_services(services)


def test_missing_filepath_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "pdf_reader")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "pdf_reader",
                "action": {},
            }), "execute")
            assert executed["success"] is False
            assert "filePath" in executed["error"]
        finally:
            stop_services(services)
