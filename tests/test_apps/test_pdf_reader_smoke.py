"""pdf_reader smoke (tests/test_apps/): manifest + one full protocol loop.

agent.md Testing rules: one smoke per app — manifest validity, then a real
execute through the simulator path. This file adds the missing tests/test_apps/
coverage and drives the loop a human drives in `python -m cli_service.server -s`:
open -> execute (read a tiny inline one-page PDF) -> observe the capped text ->
close. The PDF is built into tmp_path (no external files), so the observation is
offline and deterministic.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

# Tests in this sub-directory need the shared helpers on sys.path explicitly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app_check import (  # noqa: E402
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)

APP = "pdf_reader"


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


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_observe_close(tmp_path: Path) -> None:
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(_tiny_pdf())

    services, agent_id = make_services(tmp_path)
    try:
        install_app(services, agent_id, APP)

        opened = result_of(dispatch(services, agent_id, {
            "command": "open",
            "app_id": APP,
            "params": {"filePath": str(pdf)},
        }), "open")
        assert opened["status"] == "opened"
        assert opened["app_id"] == APP
        assert opened["tab_id"]

        executed = result_of(dispatch(services, agent_id, {
            "command": "execute",
            "app_id": APP,
            "action": {"filePath": str(pdf)},
        }), "execute")
        assert executed["success"] is True
        assert executed["page_count"] == 1
        assert isinstance(executed["text"], str)
        assert "hello pdf smoke" in executed["text"]

        closed = result_of(dispatch(services, agent_id, {
            "command": "close",
            "tab_id": opened["tab_id"],
        }), "close")
        assert closed["status"] == "closed"
    finally:
        stop_services(services)
