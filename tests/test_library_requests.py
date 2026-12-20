"""ChatGPT library ingress and its durable receipt contract."""

from pathlib import Path
from types import SimpleNamespace

import config
import archive_article
import archive_pdf
import docflow_mcp
import library_requests as library

URL = "https://chatgpt.com/space/file/libfile_123abc"
PDF = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


def test_library_queue_and_completion(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "STATE", tmp_path)
    (tmp_path / "receiver").write_text("11111111-2222-4333-8444-555555555555")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[1] == "queue":
            return SimpleNamespace(returncode=0)
        assert command[-2:] == ["--", URL]
        staged = Path(command[command.index("--source-file") + 1])
        assert staged.name == "Original.pdf"
        assert staged.read_bytes() == PDF
        return SimpleNamespace(returncode=0, stdout='DOCFLOW_PDF_RESULT {"status":"archived","pdf_path":"/pdfs/view/Original.pdf"}')

    monkeypatch.setattr(library.subprocess, "run", run)
    initial = docflow_mcp.run_archive(URL + "?source=library", kind="pdf", title="My title")
    assert initial["status"] == "queued"
    assert initial["url"] == URL
    assert docflow_mcp.run_archive(URL, kind="pdf")["request_id"] == initial["request_id"]
    assert len(calls) == 1
    downloaded = tmp_path / "Original (1).pdf"
    downloaded.write_bytes(PDF)
    final = library.complete_request(initial["request_id"], downloaded, "Original.pdf")
    assert final["status"] == "archived"
    assert final["pdf_path"] == "/pdfs/view/Original.pdf"
    assert library.get_request(initial["request_id"]) == final
    assert library.complete_request(initial["request_id"], downloaded, "Original.pdf") == final
    assert len(calls) == 2


def test_interrupted_request_is_requeued_only_when_completion_is_inactive(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "STATE", tmp_path)
    (tmp_path / "receiver").write_text("11111111-2222-4333-8444-555555555555")
    calls = []
    monkeypatch.setattr(library.subprocess, "run", lambda command, **kwargs: calls.append(command))
    first = library.request_import(URL, "article", file_name="Archive.md")
    request_id = first["request_id"]
    assert first["file_name"] == "Archive.md"
    library.record_result(request_id, {"status": "archiving"}, expected="queued")
    with library.completion_lock(request_id) as available:
        assert available
        assert library.request_import(URL, "article")["status"] == "archiving"
    assert len(calls) == 1
    retry = library.request_import(URL, "article")
    assert retry["status"] == "queued"
    assert retry["file_name"] == "Archive.md"
    assert retry["request_id"] == request_id
    assert len(calls) == 2


def test_archive_pdf_from_local_file(tmp_path):
    source = tmp_path / "Original.pdf"
    source.write_bytes(PDF)
    result = archive_pdf.archive_pdf(URL, tmp_path, 2025, source_file=source)
    assert result["status"] == "archived"
    assert (tmp_path / "Pdfs/Pdfs 2025/Original.pdf").read_bytes() == PDF
    assert archive_pdf.archive_pdf(URL, tmp_path, 2025, source_file=source)["status"] == "already_archived"


def test_archive_markdown_from_local_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    monkeypatch.setattr(config, "OPENAI_KEY", None)
    source = tmp_path / "Library article.md"
    source.write_text("# Library article\n\nOriginal text.\n")
    result = archive_article.archive_article(URL, tmp_path, 2025, source_file=source)
    assert result["status"] == "archived"
    archive = tmp_path / "Posts/Posts 2025/Library article.md"
    assert "Original text." in archive.read_text()
    assert URL in archive.read_text()
    assert archive_article.archive_article(URL, tmp_path, 2025, source_file=source)["status"] == "already_archived"
