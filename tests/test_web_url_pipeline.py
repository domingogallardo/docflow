import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline_manager import DocumentProcessor


def prepare_processor(tmp_path: Path):
    incoming = tmp_path / "Incoming"
    incoming.mkdir()
    processor = DocumentProcessor(tmp_path, 2026)
    return processor, incoming


def test_process_web_urls_downloads_markdown_and_removes_attempted_links(tmp_path, monkeypatch):
    processor, incoming = prepare_processor(tmp_path)
    ok_url = "https://example.com/good"
    bad_url = "https://example.com/bad"
    processor.links_file.write_text(
        "\n".join(
            [
                "# queue",
                ok_url,
                bad_url,
                "",
            ]
        ),
        encoding="utf-8",
    )

    def fake_download(url, *, output_dir):
        if url == bad_url:
            raise RuntimeError("extractor failed")
        output_path = output_dir / "clipper-good.md"
        output_path.write_text("---\nsource: x\n---\nBody\n", encoding="utf-8")
        return SimpleNamespace(output_path=output_path)

    monkeypatch.setattr("pipeline_manager.download_url_to_markdown", fake_download)

    generated = processor.process_web_urls()

    assert generated == [incoming / "clipper-good.md"]
    assert processor.links_file.read_text(encoding="utf-8") == "# queue\n"
    assert ok_url in processor.processed_history.read_text(encoding="utf-8")
    failed_text = processor.links_failed.read_text(encoding="utf-8")
    assert bad_url in failed_text
    assert "extractor failed" in failed_text


def test_process_web_urls_passes_and_clears_source_x_post_metadata(tmp_path, monkeypatch):
    processor, incoming = prepare_processor(tmp_path)
    article_url = "https://example.com/from-tweet"
    tweet_url = "https://x.com/user/status/123"
    processor.links_file.write_text(f"{article_url}\n", encoding="utf-8")
    processor.tweet_article_sources.write_text(
        json.dumps({article_url: tweet_url}) + "\n",
        encoding="utf-8",
    )

    def fake_download(url, *, output_dir, source_x_post_url):
        assert url == article_url
        assert output_dir == incoming
        assert source_x_post_url == tweet_url
        output_path = output_dir / "clipper-from-tweet.md"
        output_path.write_text(
            f"---\nsource_url: {url}\ntweet_url: {source_x_post_url}\n---\nBody\n",
            encoding="utf-8",
        )
        return SimpleNamespace(output_path=output_path)

    monkeypatch.setattr("pipeline_manager.download_url_to_markdown", fake_download)

    generated = processor.process_web_urls()

    assert generated == [incoming / "clipper-from-tweet.md"]
    assert not processor.tweet_article_sources.exists()


def test_process_web_urls_removes_failed_links_from_queue(tmp_path, monkeypatch):
    processor, _ = prepare_processor(tmp_path)
    url = "https://example.com/bad"
    processor.links_file.write_text(f"# queue\n{url}\n", encoding="utf-8")

    def fake_download(url, *, output_dir):
        raise RuntimeError("network failed")

    monkeypatch.setattr("pipeline_manager.download_url_to_markdown", fake_download)

    generated = processor.process_web_urls()

    assert generated == []
    assert processor.links_file.read_text(encoding="utf-8") == "# queue\n"
    assert not processor.processed_history.exists()
    assert "network failed" in processor.links_failed.read_text(encoding="utf-8")


def test_remove_urls_from_links_file_removes_lines_containing_processed_urls(tmp_path):
    links = tmp_path / "links.txt"
    links.write_text(
        "\n".join(
            [
                "# queue",
                "- https://example.com/one).",
                "https://example.com/two",
                "plain note",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    DocumentProcessor._remove_urls_from_links_file(links, ["https://example.com/one"])

    assert links.read_text(encoding="utf-8") == "# queue\nhttps://example.com/two\nplain note\n"


def test_successful_retry_clears_only_its_previous_failures(tmp_path, monkeypatch):
    processor, incoming = prepare_processor(tmp_path)
    url = 'https://example.com/recovered'
    other = url + '/still-failing'
    processor.links_file.write_text(url + '\n')
    other_line = f'2026-11-16 08:00:00\t{other}\tSee {url}\n'
    processor.links_failed.write_text(
        f'2026-11-15 08:00:00\t{url}\tExtraction failed\n' + other_line
        + f'2026-11-16 08:00:00\t{url}\tExtraction failed again\n')
    output = incoming / 'clipper-recovered.md'
    output.write_text('Recovered content')
    monkeypatch.setattr('pipeline_manager.download_url_to_markdown',
                        lambda *args, **kwargs: SimpleNamespace(output_path=output))
    processor.process_web_urls()
    assert processor.links_failed.read_text() == other_line


@pytest.mark.parametrize("location", ["archived", "staged", "history-only", "missing-html"])
def test_retry_of_redirected_url_reuses_only_an_existing_clip(tmp_path, monkeypatch, location):
    processor, incoming = prepare_processor(tmp_path)
    original = "https://newsletter.example/track?id=one&sig=123"
    final = "https://newsletter.example/issues/one"
    processor.links_file.write_text(f"{original}\n")
    if location != "staged":
        processor.processed_history.write_text(f"{original} - 2025-12-31 23:59:59\n")
    if location != "history-only":
        path = incoming / "clipper-one.md"
        if location != "staged":
            path = tmp_path / "Posts" / "Posts 2025" / "Issue one.md"
            path.parent.mkdir(parents=True)
            if location == "archived":
                path.with_suffix(".html").write_text("<p>Archived clip</p>")
        path.write_text(
            f'---\nsource_url: {final}\ndocflow_final_url: {final}\n'
            f'docflow_original_url: "{original}"\n---\nBody\n'
        )
    downloads = []
    output = incoming / "clipper-new.md"

    def fake_download(url, *, output_dir):
        downloads.append(url)
        return SimpleNamespace(output_path=output)

    monkeypatch.setattr("pipeline_manager.download_url_to_markdown", fake_download)

    reused = location in {"archived", "staged"}
    assert processor.process_web_urls() == ([] if reused else [output])
    assert downloads == ([] if reused else [original])
    assert original not in processor.links_file.read_text()
    assert original in processor.processed_history.read_text()
