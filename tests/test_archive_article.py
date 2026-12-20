"""Direct article ingestion and its MCP result contract."""

from types import SimpleNamespace

import pytest

import archive_article as article
import config
import docflow_mcp


def test_archive_is_immediate_and_reuses_redirected_article(tmp_path, monkeypatch):
    url = "https://example.com/redirect"
    incoming = tmp_path / "Incoming"
    incoming.mkdir()
    queued = incoming / "links.txt"
    queued.write_text("https://example.com/other\n")
    unrelated = incoming / "Unrelated.md"
    unrelated.write_text("# Leave this for the scheduled pipeline\n")
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    monkeypatch.setattr(config, "OPENAI_KEY", None)

    def download(requested_url, *, output_dir):
        assert requested_url == url
        path = output_dir / "Article.md"
        path.write_text(
            "---\nsource_url: https://example.com/final\n"
            f"docflow_original_url: {url}\n---\n# Article\n\nArticle body.\n"
        )
        return SimpleNamespace(output_path=path)

    monkeypatch.setattr(article, "download_url_to_markdown", download)
    result = article.archive_article(url, tmp_path, 2025)
    assert result == {"status": "archived", "article_path": "/posts/raw/Posts%202025/Article.html"}
    assert (tmp_path / "Posts/Posts 2025/Article.html").is_file()
    assert queued.read_text() == "https://example.com/other\n"
    assert unrelated.is_file()

    def unexpected_download(*args, **kwargs):
        pytest.fail("Downloaded an archived article again")

    monkeypatch.setattr(article, "download_url_to_markdown", unexpected_download)
    repeated = article.archive_article(url, tmp_path, 2026)
    assert repeated == {**result, "status": "already_archived"}
    assert (incoming / "processed_history.txt").read_text().count(url) == 1


@pytest.mark.parametrize("url", ["ftp://example.com/article", "https://name:secret@example.com", "https://example.com/a\x00b"])
def test_archive_rejects_invalid_url_without_writes(tmp_path, url):
    with pytest.raises(ValueError):
        article.archive_article(url, tmp_path, 2025)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("returncode", "stdout", "status"), [
    (75, "", "busy"),
    (1, "", "failed"),
    (0, 'DOCFLOW_ARTICLE_RESULT {"status":"archived","article_path":"/posts/raw/article.html"}\n', "archived"),
    (1, 'DOCFLOW_ARTICLE_RESULT {"status":"archived","article_path":"/posts/raw/article.html"}\n', "archived"),
])
def test_mcp_archive_result(monkeypatch, returncode, stdout, status):
    def run(command, **kwargs):
        assert command[-3:] == ["--article-url", "--", "https://example.com/article"]
        assert "CONTROL_PLANE_API_KEY" not in kwargs["env"]
        return SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")

    monkeypatch.setenv("CONTROL_PLANE_API_KEY", "test-token")
    monkeypatch.setattr(docflow_mcp.subprocess, "run", run)
    result = docflow_mcp.run_archive("https://example.com/article")
    assert result["status"] == status
    if stdout and returncode:
        assert "index failed" in result["message"]


@pytest.mark.parametrize("kind", ["article", "pdf"])
def test_mcp_passes_reading_option(monkeypatch, kind):
    def run(command, **kwargs):
        assert command[-4:] == [f"--{kind}-url", "--reading", "--", "https://example.com/doc"]
        return SimpleNamespace(returncode=0, stdout=f'DOCFLOW_{kind.upper()}_RESULT {{"status":"archived","stage":"reading"}}\n')

    monkeypatch.setattr(docflow_mcp.subprocess, "run", run)
    assert docflow_mcp.run_archive("https://example.com/doc", kind=kind, reading=True)["stage"] == "reading"
