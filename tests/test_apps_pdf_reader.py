"""pdf_reader: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a tab,
execute a real PDF read, and confirm the result flows back through _dispatch
exactly as a human would drive `python main.py -s`. The PDF is a tiny inline
fixture built into tmp_path (no external files).
"""

from __future__ import annotations

from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _tiny_pdf() -> bytes:
    """A one-page PDF with a real F1/Helvetica text stream, xref offsets computed."""
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
    ]
    content = b"BT /F1 18 Tf 20 100 Td (hello pdf smoke) Tj ET\n"
    stream = b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"endstream"
    objs.append(stream)
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def test_manifest_valid() -> None:
    assert check_manifest("pdf_reader") == []


def test_open_execute_extracts_text(tmp_path: Path) -> None:
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(_tiny_pdf())

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, "pdf_reader")

        # open a tab (protocol loop step). The open interface only shows the
        # pending request; extracted text appears on the execute result.
        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": "pdf_reader",
            "params": {"filePath": str(pdf)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == "pdf_reader"
        # KNOWN BASELINE: the open interface carries only tab metadata — no
        # execute results (text/page_count) leak here. Structural, not wording.
        assert set(opened) == {"app_id", "interface", "status", "tab_id"}

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": "pdf_reader",
            "action": {"filePath": str(pdf)},
        }), "execute")
        assert executed["success"] is True
        assert executed["page_count"] == 1
        assert isinstance(executed["text"], str)
        assert "hello pdf smoke" in executed["text"]
    finally:
        stop_services(services)


def test_missing_filepath_fails_cleanly(tmp_path: Path) -> None:
    services, agent_id = make_services(tmp_path)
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
