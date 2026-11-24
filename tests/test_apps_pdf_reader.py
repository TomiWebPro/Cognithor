"""pdf_reader: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, execute a real PDF read, and confirm the result flows back through
_dispatch exactly as a human would drive `python main.py -s`.

The open interface only shows the pending request ("Not executed yet"); the
extracted text appears on the execute result. Tests observe structure, not
wording.
"""

from __future__ import annotations

import logging

import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _tiny_pdf(path: Path) -> Path:
    """Write a one-page PDF with a short text stream (no external fixtures)."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=120, height=120)
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 12 60 Td (hello pdf smoke) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)}),
    })
    with open(path, "wb") as fh:
        writer.write(fh)
    return path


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
    assert check_manifest("pdf_reader") == []


def test_open_execute_and_observe() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        pdf = _tiny_pdf(tmp / "tiny.pdf")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "pdf_reader")

            # open a tab (protocol loop step). The open interface only shows the
            # pending request; readable text appears only after execute.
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
            assert executed["encrypted"] is False
            assert isinstance(executed["text"], str)
            assert executed["chars"] == len(executed["text"])
        finally:
            stop_services(services)


def test_missing_file_path_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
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
