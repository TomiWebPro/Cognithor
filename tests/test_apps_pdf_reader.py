"""pdf_reader: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real extraction of a tiny inline-built PDF, and confirm results
flow back through _dispatch exactly as a human would drive `python main.py -s`.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _build_mini_pdf() -> bytes:
    """Return a valid one-page PDF with extractable text, no external files."""
    content = b"BT /F1 12 Tf 72 120 Td (Hello PDF World) Tj ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += b"trailer\n<< /Size " + str(len(objs) + 1).encode() + b" /Root 1 0 R >>\n"
    out += b"startxref\n" + str(xref_pos).encode() + b"\n%%EOF\n"
    return bytes(out)


def test_manifest_valid() -> None:
    assert check_manifest("pdf_reader") == []


def test_open_execute_and_text() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        pdf = tmp / "sample.pdf"
        pdf.write_bytes(_build_mini_pdf())

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "pdf_reader")

            # open a tab; the open interface is the request view only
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
            assert "Hello PDF World" in executed["text"]
        finally:
            stop_services(services)


def test_missing_file_path_fails_cleanly() -> None:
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