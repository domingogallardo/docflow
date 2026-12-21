#!/usr/bin/env python3
"""
Tests for DocumentProcessor
"""
import json
from pathlib import Path

from pipeline_manager import DocumentProcessor, PIPELINE_TARGETS


def test_markdown_ingestion_classifies_only_new_posts_and_retries(tmp_path, monkeypatch):
    from utils import classify_post_topics_2026 as topics
    from utils.build_browse_index import build_browse_site

    processor = DocumentProcessor(tmp_path, 2026)
    processor.incoming.mkdir()
    current = processor.posts_dest / "new.html"
    archived = processor.posts_dest / "existing.html"
    transcript = processor.podcasts_dest / "podcast.html"
    for path in (current, archived, transcript):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    current.with_suffix(".md").write_text(
        "---\ndocflow_summary: Mathematical proof\n---\n# New post\n", encoding="utf-8",
    )
    moves = iter(([current, transcript], [], []))
    monkeypatch.setattr(processor.markdown_processor, "process_markdown", lambda: next(moves))
    results = []

    def run_classifier(api_key, articles, paths, questions, state, state_path, **options):
        assert paths == ["Posts/Posts 2026/new.html"]
        assert articles[paths[0]].shared_input() == {"title": "New post", "summary": "Mathematical proof"}
        results.append(paths)
        if len(results) == 1:
            raise ValueError("Temporary classification error")

        def decide(_body):
            return {"answers": [
                {"name": q["name"], "type": "predicate", "probability": float(q["name"] == "matematicas")}
                for q in questions
            ]}

        topics.classify(articles, paths, questions, state, state_path, decide, **options)

    monkeypatch.setattr(topics, "classify_with_openai", run_classifier)
    queue = tmp_path / "state" / "post_topics_2026_pending.json"
    assert processor.process_targets(["md"])
    assert json.loads(queue.read_text()) == {"paths": ["Posts/Posts 2026/new.html"]}
    assert processor.process_targets(["md"])
    assert not queue.exists()
    assert processor.process_targets(["md"])
    assert len(results) == 2
    build_browse_site(tmp_path)
    page = tmp_path / "_site" / "browse" / "posts" / "Posts 2026" / "index.html"
    assert "data-dg-content-filter='post-matematicas'" in page.read_text()


class StubImageNamer:
    def __init__(self, mapping: dict[str, str | None] | None = None) -> None:
        self.mapping = mapping or {}

    def describe_filename(self, image_path: Path) -> str | None:
        return self.mapping.get(image_path.name)


def test_document_processor_integration(tmp_path):
    """Full integration test of the pipeline using temporary directories."""
    
    # 1. Prepare directory structure.
    incoming = tmp_path / "Incoming"
    incoming.mkdir()
    
    # 2. Create test files.
    # Test PDF.
    pdf_file = incoming / "test.pdf"
    pdf_file.write_bytes(b"%PDF-1.4 test content")
    
    # Snipd podcast file.
    podcast_file = incoming / "snipd_test.md"
    podcast_content = """---
source: podcast
---
# Test Podcast

## Episode metadata
- Episode title: Test Episode
- Show: Test Show
- Owner / Host: Test Host

## Snips
- Some test content
"""
    podcast_file.write_text(podcast_content, encoding="utf-8")
    
    # Generic Markdown.
    generic_md = incoming / "nota.md"
    generic_md.write_text("# Nota\n\nContenido", encoding="utf-8")

    # Test image.
    image_file = incoming / "sample.png"
    image_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    
    # 4. Create and run processor.
    processor = DocumentProcessor(tmp_path, 2025)
    # Avoid Playwright/X calls in tests.
    processor.process_tweet_urls = list
    processor.markdown_processor.title_updater.update_titles = lambda files, renamer: None
    processor.image_processor.image_namer = StubImageNamer({"sample.png": "Desk notes screenshot"})
    success = processor.process_all()
    
    # 6. Verify the pipeline ran successfully.
    assert success is True
    
    # 7. Verify files were moved correctly.
    assert (tmp_path / "Podcasts" / "Podcasts 2025" / "Test Show - Test Episode.md").exists()
    assert (tmp_path / "Posts" / "Posts 2025").exists()
    assert (tmp_path / "Pdfs" / "Pdfs 2025" / "test.pdf").exists()
    images_dir = tmp_path / "Images" / "Images 2025"
    assert (images_dir / "Desk notes screenshot.png").exists()
    gallery_file = images_dir / "gallery.html"
    assert gallery_file.exists()
    assert "Desk notes screenshot.png" in gallery_file.read_text(encoding="utf-8")
    posts_dir = tmp_path / "Posts" / "Posts 2025"
    assert (posts_dir / "nota.md").exists()
    assert (posts_dir / "nota.html").exists()


def test_process_all_runs_tweets_before_urls(tmp_path):
    """Full pipeline should queue article links from tweets before URL download."""
    incoming = tmp_path / "Incoming"
    incoming.mkdir()
    processor = DocumentProcessor(tmp_path, 2025)
    calls: list[str] = []

    for target in PIPELINE_TARGETS:
        handler_name = {
            "tweets": "process_tweets_pipeline",
            "urls": "process_web_urls",
            "podcasts": "process_podcasts",
            "pdfs": "process_pdfs",
            "images": "process_images",
            "md": "process_markdown",
        }[target]

        def handler(*args, target=target, **kwargs):
            calls.append(target)
            return []

        setattr(processor, handler_name, handler)

    processor.register_all_files = lambda: None

    processor.process_weekly_articles = lambda: calls.append("weekly articles")
    assert processor.process_all() is True
    assert calls[:2] == ["tweets", "urls"]


def test_process_podcasts_only(tmp_path):
    """Specific test for podcast processing."""
    
    # Prepare.
    incoming = tmp_path / "Incoming"
    incoming.mkdir()
    
    podcast_file = incoming / "podcast.md"
    podcast_content = """---
source: podcast
---
# Test Podcast

## Episode metadata
- Episode title: Amazing Episode
- Show: Great Show
- Owner / Host: Host Name

## Snips
- Great content here
"""
    podcast_file.write_text(podcast_content, encoding="utf-8")
    
    processor = DocumentProcessor(tmp_path, 2025)
    
    # Run only the podcasts phase.
    moved_podcasts = processor.process_podcasts()
    
    # Verify - may be 1 or 2 files depending on HTML generation.
    assert len(moved_podcasts) >= 1  # At least the .md
    assert (tmp_path / "Podcasts" / "Podcasts 2025" / "Great Show - Amazing Episode.md").exists()
    
    # External scripts are not run (integrated in processors): no runner validation.
