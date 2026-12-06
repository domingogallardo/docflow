"""Archive one web article under the lock acquired by bin/docflow.sh."""

import argparse
import json
from pathlib import Path
from urllib.parse import quote

import config as cfg
from capture_queue import completed_document, document_index, valid_url
from pipeline_manager import DocumentProcessor
from web_clipper_wrapper import download_url_to_markdown, read_urls_from_file


def archive_article(url: str, base_dir: Path, year: int) -> dict[str, str]:
    """Download a single URL and verify the resulting archived Markdown and HTML."""
    url = valid_url(url)
    if any(ord(char) < 32 or char in '<>"' for char in url):
        raise ValueError("Invalid characters in article URL")

    processor = DocumentProcessor(base_dir, year)
    by_url, _ = document_index(base_dir)
    path = by_url.get(url)
    already_archived = path is not None and completed_document(path, base_dir)
    if not already_archived:
        if path is None or path.parent != processor.incoming:
            path = download_url_to_markdown(url, output_dir=processor.incoming).output_path
        moved = processor.process_markdown([path])
        path = next((item for item in moved if item.suffix == ".md"), None)
        if path is None or not completed_document(path, base_dir):
            raise RuntimeError("The archived Markdown and HTML could not both be verified")
        processor.register_all_files()

    if url not in read_urls_from_file(processor.processed_history):
        processor._append_url_history([url], history_path=processor.processed_history)
    html = path.with_suffix(".html").relative_to(base_dir / "Posts")
    return {
        "status": "already_archived" if already_archived else "archived",
        "article_path": "/posts/raw/" + quote(html.as_posix()),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--year", type=int)
    args = parser.parse_args()
    try:
        result = archive_article(args.url, cfg.BASE_DIR, args.year or cfg.get_default_year())
    except Exception as exc:
        parser.exit(1, f"Article archival failed: {exc}\n")
    print("DOCFLOW_ARTICLE_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
