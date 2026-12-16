import os
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import Mock
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from automation.files import Files
from database.store import Database
from integrations import documents
from tools.registry import Registry, Run, ToolError


def word_sample(xml):
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return output.getvalue()


def pdf_sample():
    content = b"BT /F1 12 Tf 30 50 Td (Review PDF) Tj ET"
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 500 500]"
        b"/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        f"<</Length {len(content)}>>\nstream\n".encode() + content + b"\nendstream",
    ]
    stream = BytesIO(b"")
    stream.write(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(stream.tell())
        stream.write(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    start = stream.tell()
    stream.write(b"xref\n0 6\n0000000000 65535 f \n")
    for position in offsets:
        stream.write(f"{position:010} 00000 n \n".encode())
    stream.write(f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{start}\n%%EOF".encode())
    return stream.getvalue()


def test_real_pdf_and_docx():
    pdf = pytest.importorskip("PySide6.QtPdf")
    assert pdf.QPdfDocument
    run = Run(Event(), monotonic() + 30)
    assert documents._extract(pdf_sample(), ".pdf", run) == ("Review PDF", False)
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>Review</w:t><w:tab/><w:t>DOCX</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    assert documents._extract(word_sample(xml), ".docx", run) == ("Review\tDOCX", False)
    with pytest.raises(ToolError, match="declaration"):
        documents._word_text(word_sample("<!DOCTYPE doc><doc/>"))


@pytest.fixture
def workspace(tmp_path):
    pytest.importorskip("win32file")
    db = Database(tmp_path / "registry.sqlite3")
    db.open()
    try:
        with TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            files = Files(root)
            reg = Registry(db, documents.catalog(files), Mock(return_value=False), lambda: None)
            yield root, files, reg
    finally:
        db.close()


def test_guarded_search_and_extraction(workspace):
    root, _, reg = workspace
    (root / "nested").mkdir()
    (root / "nested/Report.txt").write_text("Ready for review", encoding="utf-16")
    (root / "extra.txt").write_text("not shared")
    os.link(root / "extra.txt", root / "alias.txt")
    (root / "broken.docx").write_bytes(b"sample")
    results = reg.dispatch("documents.search", {"query": "REVIEW"}, Event())
    assert results["matches"] == [
        {"path": str(Path("nested/Report.txt")), "excerpt": "Ready for review"}
    ]
    assert results["examined"] == 4 and sum(results["skipped"].values()) == 3
    assert results["truncated"]
    found = reg.dispatch("documents.extract", {"path": "nested/Report.txt"}, Event())
    assert found["text"] == "Ready for review" and not found["truncated"]
    for path in ("../Report.txt", "alias.txt", "extra.txt", "sample.exe"):
        with pytest.raises(ToolError):
            reg.dispatch("documents.extract", {"path": path}, Event())


def test_real_multiformat_search(workspace):
    pytest.importorskip("PySide6.QtPdf")
    root, _, reg = workspace
    (root / "A.pdf").write_bytes(pdf_sample())
    (root / "B.docx").write_bytes(
        word_sample(
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Review DOCX</w:t></w:r></w:p></w:body></w:document>"
        )
    )
    (root / "C.txt").write_text("Review TXT")
    result = reg.dispatch("documents.search", {"query": "review"}, Event())
    assert {hit["excerpt"] for hit in result["matches"]} == {
        "Review DOCX",
        "Review PDF",
        "Review TXT",
    }
    assert not result["truncated"] and not result["skipped"]


def test_revocation_discards_extracted_text(workspace, monkeypatch):
    root, files, reg = workspace
    (root / "notes.txt").write_text("private")

    def revoke(*args):
        files.grant(None)
        return "private", False

    monkeypatch.setattr(documents, "_extract", revoke)
    with pytest.raises(ToolError, match="permission changed"):
        reg.dispatch("documents.extract", {"path": "notes.txt"}, Event())


def test_search_reports_unavailable_backend(workspace, monkeypatch):
    root, _, reg = workspace
    (root / "report.pdf").write_bytes(pdf_sample())
    (root / "report.txt").write_text("Review")
    missing = "Install the desktop extra with QtPdf for PDF extraction."
    monkeypatch.setattr(documents, "_pdf_text", Mock(side_effect=documents.DocumentError(missing)))
    found = reg.dispatch("documents.search", {"query": "review"}, Event())
    assert found["matches"][0]["path"] == "report.txt"
    assert found["skipped"] == {missing: 1} and found["truncated"]
