"""ChatGPT library ingress and its durable receipt contract."""

from pathlib import Path
from types import SimpleNamespace
from datetime import date
import os

import config
import archive_article
import archive_pdf
import docflow_mcp
import library_requests as library
from utils import split_front_matter
from utils import build_browse_index
from utils.site_state import is_done, is_reading, set_done_path, pop_reading_path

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
    rel_path = "Pdfs/Pdfs 2025/Original.pdf"
    assert not is_reading(tmp_path, rel_path)
    set_done_path(tmp_path, rel_path)
    promoted = archive_pdf.archive_pdf(URL, tmp_path, 2025, source_file=source, reading=True)
    assert promoted["status"] == "already_archived"
    assert promoted["stage"] == "reading"
    assert is_reading(tmp_path, rel_path)
    assert not is_done(tmp_path, rel_path)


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
    rel_path = "Posts/Posts 2025/Library article.html"
    assert not is_reading(tmp_path, rel_path)
    assert archive_article.archive_article(URL, tmp_path, 2025, source_file=source, reading=True)["stage"] == "reading"
    assert is_reading(tmp_path, rel_path)


def test_new_library_markdown_is_in_todays_browse_even_when_read_or_done(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    monkeypatch.setattr(config, "OPENAI_KEY", None)
    monkeypatch.setattr(archive_article, "utc_now_iso", lambda: "2026-12-20T12:00:00Z")
    monkeypatch.setattr(build_browse_index, "_local_today", lambda: date(2026, 12, 20))
    source = tmp_path / "Library article.md"
    source.write_text("---\ndocflow_ingested_at: 2020-01-01T12:00:00Z\n---\n\n# Library article\n\nOriginal text.\n")
    archive_article.archive_article(URL, tmp_path, 2026, source_file=source, reading=True)
    rel_path = "Posts/Posts 2026/Library article.html"
    html = tmp_path / rel_path
    meta, _ = split_front_matter(html.with_suffix(".md").read_text())
    assert meta["docflow_ingested_at"] == "2026-12-20T12:00:00Z"
    assert 'name="docflow-ingested-at"' in html.read_text()
    assert '2026-12-20T12:00:00Z' in html.read_text()
    year_page = tmp_path / "_site/browse/posts/Posts 2026/index.html"
    for icon in ("⚡", "✅"):
        build_browse_index.build_browse_site(tmp_path)
        page = year_page.read_text()
        assert "Hoy</h3>" in page
        assert page.index("Hoy</h3>") < page.index(">Library article.html</a>")
        assert "Sin fecha" not in page
        assert icon in page
        pop_reading_path(tmp_path, rel_path)
        set_done_path(tmp_path, rel_path)


def test_existing_library_markdown_recovers_ingest_time_without_changing_mtimes(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    monkeypatch.setattr(config, "OPENAI_KEY", None)
    posts = tmp_path / "Posts/Posts 2025"
    posts.mkdir(parents=True)
    md, html = posts / "Library article.md", posts / "Library article.html"
    md.write_text(f"---\ndocflow_original_url: {URL}\ndocflow_html_generated_at: 2025-11-02T12:34:56Z\n---\n\n# Original")
    html.write_text("<html><head></head><body>Original</body></html>")
    for path in (md, html):
        os.utime(path, ns=(1_760_000_000_000_000_000, 1_760_000_000_123_456_789))
    old_mtimes = [p.stat().st_mtime_ns for p in (md, html)]
    result = archive_article.archive_article(URL, tmp_path, 2025, existing_only=True)
    assert result["status"] == "already_archived"
    assert [p.stat().st_mtime_ns for p in (md, html)] == old_mtimes
    meta, body = split_front_matter(md.read_text())
    assert body.strip() == "# Original"
    assert meta["docflow_ingested_at"] == "2025-11-02T12:34:56Z"
    assert 'name="docflow-ingested-at"' in html.read_text()
    assert '2025-11-02T12:34:56Z' in html.read_text()


def test_reading_library_request_and_existing_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "STATE", tmp_path)
    (tmp_path / "receiver").write_text("11111111-2222-4333-8444-555555555555")
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if command[1] == "queue":
            return SimpleNamespace(returncode=0)
        assert "--reading" in command
        status = "archived" if "--source-file" in command else "already_archived"
        return SimpleNamespace(returncode=0, stdout=(
            'DOCFLOW_PDF_RESULT {"status":"' + status + '","pdf_path":"/pdfs/view/Original.pdf","stage":"reading"}'
        ))

    monkeypatch.setattr(library.subprocess, "run", run)
    initial = docflow_mcp.run_archive(URL, kind="pdf", reading=True)
    assert initial["reading"] is True
    downloaded = tmp_path / "Original.pdf"
    downloaded.write_bytes(PDF)
    final = library.complete_request(initial["request_id"], downloaded, "Original.pdf")
    assert final["stage"] == "reading"
    assert final["status"] == "archived"
    repeated = docflow_mcp.run_archive(URL, kind="pdf", reading=True)
    assert repeated["request_id"] == initial["request_id"]
    assert repeated["stage"] == "reading"
    assert "--existing-only" in commands[-1]
    assert "--source-file" not in commands[-1]
    assert len(commands) == 3


def test_reading_added_during_an_active_library_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "STATE", tmp_path)
    (tmp_path / "receiver").write_text("11111111-2222-4333-8444-555555555555")

    def run(command, **kwargs):
        if command[1] == "queue":
            return SimpleNamespace(returncode=0)
        if "--source-file" in command:
            assert "--reading" not in command
            late = library.request_import(URL, "article", reading=True)
            assert late["status"] == "archiving"
            return SimpleNamespace(returncode=0, stdout='DOCFLOW_ARTICLE_RESULT {"status":"archived","article_path":"/posts/raw/article.html"}')
        assert "--reading" in command and "--existing-only" in command
        return SimpleNamespace(returncode=0, stdout='DOCFLOW_ARTICLE_RESULT {"status":"already_archived","stage":"reading","article_path":"/posts/raw/article.html"}')

    monkeypatch.setattr(library.subprocess, "run", run)
    initial = library.request_import(URL, "article")
    downloaded = tmp_path / "Original.md"
    downloaded.write_text("# Original")
    result = library.complete_request(initial["request_id"], downloaded, "Original.md")
    assert result["stage"] == "reading"
    assert result["reading"] is True
