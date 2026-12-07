"""Direct PDF download, file naming and MCP result handling."""

from types import SimpleNamespace

import pytest
import requests

import archive_pdf as pdf
import docflow_mcp
from utils import split_front_matter


PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


class Download:
    def __init__(self, content=PDF, disposition="", url="https://example.com/download", status=200):
        self.content = content
        self.headers = {"Content-Disposition": disposition}
        self.url = url
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))

    def iter_content(self, chunk_size):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start:start + chunk_size]


def test_archive_uses_title_and_reuses_pdf_by_source_url(tmp_path, monkeypatch):
    url = "https://example.com/download?id=123"
    response = Download(disposition='attachment; filename="original.pdf"')
    monkeypatch.setattr(pdf.requests, "get", lambda *args, **kwargs: response)
    incoming = tmp_path / "Incoming"
    incoming.mkdir()
    existing = incoming / "Other.pdf"
    existing.write_bytes(PDF)

    result = pdf.archive_pdf(url, tmp_path, 2026, title="Memoria de gestión")
    assert result == {"status": "archived", "title": "Memoria de gestión",
                      "pdf_path": "/pdfs/view/Pdfs%202026/Memoria%20de%20gesti%C3%B3n.pdf"}
    stored = tmp_path / "Pdfs/Pdfs 2026/Memoria de gestión.pdf"
    assert stored.read_bytes() == PDF
    metadata, _ = split_front_matter(stored.with_suffix(".md").read_text())
    assert metadata["title"] == "Memoria de gestión"
    assert metadata["source_url"] == url
    assert existing.is_file()
    assert not (incoming / "links.txt").exists()

    def unexpected_download(*args, **kwargs):
        pytest.fail("Downloaded an archived PDF again")

    monkeypatch.setattr(pdf.requests, "get", unexpected_download)
    repeat = pdf.archive_pdf(url, tmp_path, 2027, title="Otro título")
    assert repeat == {**result, "status": "already_archived"}


def test_archive_uses_download_filename_and_preserves_a_namesake(tmp_path, monkeypatch):
    response = Download(disposition="attachment; filename*=UTF-8''Acta%20p%C3%BAblica.pdf")
    monkeypatch.setattr(pdf.requests, "get", lambda *args, **kwargs: response)
    destination = tmp_path / "Pdfs/Pdfs 2026"
    destination.mkdir(parents=True)
    previous = destination / "Acta pública.pdf"
    previous.write_bytes(b"existing PDF")

    result = pdf.archive_pdf("https://example.com/redirect", tmp_path, 2026)
    assert result["title"] == "Acta pública"
    assert (destination / "Acta pública (1).pdf").read_bytes() == PDF
    assert previous.read_bytes() == b"existing PDF"


@pytest.mark.parametrize("body", [b"<html>Sign in</html>", b"x" * 2048, PDF[:-7]])
def test_invalid_or_incomplete_download_never_appears_in_library(tmp_path, monkeypatch, body):
    monkeypatch.setattr(pdf.requests, "get", lambda *args, **kwargs: Download(body))
    with pytest.raises(ValueError, match="did not return"):
        pdf.archive_pdf("https://example.com/download", tmp_path, 2026)
    assert not list(tmp_path.iterdir())


def test_mcp_preserves_pdf_failure_and_passes_optional_title(monkeypatch):
    def run(command, **kwargs):
        assert command[-4:] == ["--pdf-url", "--title=Mi PDF", "--", "https://example.com/report.pdf"]
        return SimpleNamespace(
            returncode=1, stderr="", stdout='DOCFLOW_PDF_RESULT {"status":"failed","message":"Missing PDF"}\n',
        )

    monkeypatch.setattr(docflow_mcp.subprocess, "run", run)
    result = docflow_mcp.run_archive("https://example.com/report.pdf", kind="pdf", title="Mi PDF")
    assert result == {"status": "failed", "message": "Missing PDF"}
