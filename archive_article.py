"""Archive one web article under the lock acquired by bin/docflow.sh."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from urllib.parse import quote

import config as cfg
from capture_queue import completed_document, document_index, valid_url
from library_requests import library_url
from pipeline_manager import DocumentProcessor
from path_utils import unique_path
from utils import split_front_matter, update_html_meta_tags, upsert_front_matter, utc_now_iso
from utils.site_state import move_to_reading
from web_clipper_wrapper import download_url_to_markdown, read_urls_from_file


def repair_library_ingest_time(path: Path) -> None:
    """Recover the original ingest time for a library post missing its date."""
    original = path.read_text(encoding="utf-8")
    meta, _ = split_front_matter(original)
    if meta.get("docflow_ingested_at"):
        return

    # Earlier library imports recorded the HTML conversion time but lacked
    # docflow_ingested_at. Fall back to the existing HTML modification time.
    html = path.with_suffix(".html")
    md_stat, html_stat = path.stat(), html.stat()
    generated_at = meta.get("docflow_html_generated_at", "")
    try:
        generated = datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        if generated.tzinfo is None:
            raise ValueError("Missing timezone")
    except ValueError:
        generated = datetime.fromtimestamp(html_stat.st_mtime, timezone.utc)
    ingested_at = generated.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    values = {"docflow_ingested_at": ingested_at}
    try:
        path.write_text(upsert_front_matter(original, values), encoding="utf-8")
        update_html_meta_tags(html, values)
    except OSError:
        path.write_text(original, encoding="utf-8")
        raise
    finally:
        os.utime(path, ns=(md_stat.st_atime_ns, md_stat.st_mtime_ns))
        os.utime(html, ns=(html_stat.st_atime_ns, html_stat.st_mtime_ns))


def archive_article(url: str, base_dir: Path, year: int, *, source_file: Path | None = None,
                    reading: bool = False, existing_only: bool = False) -> dict[str, str]:
    """Download a single URL and verify the resulting archived Markdown and HTML."""
    url = valid_url(url)
    if any(ord(char) < 32 or char in '<>"' for char in url):
        raise ValueError("Invalid characters in article URL")

    processor = DocumentProcessor(base_dir, year)
    by_url, _ = document_index(base_dir)
    path = by_url.get(url)
    already_archived = path is not None and completed_document(path, base_dir)
    if existing_only and not already_archived:
        raise ValueError("The archived article could not be found.")
    if not already_archived:
        if path is None or path.parent != processor.incoming:
            if source_file is None:
                path = download_url_to_markdown(url, output_dir=processor.incoming).output_path
            else:
                if source_file.suffix.lower() != ".md":
                    raise ValueError("The library document must be a Markdown file.")
                body = source_file.read_text(encoding="utf-8-sig")
                if not body.strip():
                    raise ValueError("The library Markdown file is empty.")
                processor.incoming.mkdir(parents=True, exist_ok=True)
                path = unique_path(processor.incoming / source_file.name)
                path.write_text(upsert_front_matter(body, {"docflow_original_url": url,
                                                         "docflow_ingested_at": utc_now_iso()},
                                                    defaults={"source_url": url}), encoding="utf-8")
        moved = processor.process_markdown([path])
        path = next((item for item in moved if item.suffix == ".md"), None)
        if path is None or not completed_document(path, base_dir):
            raise RuntimeError("The archived Markdown and HTML could not both be verified")
        processor.register_all_files()

    if library_url(url):
        repair_library_ingest_time(path)

    if url not in read_urls_from_file(processor.processed_history):
        processor._append_url_history([url], history_path=processor.processed_history)
    html = path.with_suffix(".html").relative_to(base_dir / "Posts")
    result = {
        "status": "already_archived" if already_archived else "archived",
        "article_path": "/posts/raw/" + quote(html.as_posix()),
    }
    if reading:
        move_to_reading(base_dir, (Path("Posts") / html).as_posix())
        result["stage"] = "reading"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--year", type=int)
    parser.add_argument("--source-file", type=Path)
    parser.add_argument("--reading", action="store_true")
    parser.add_argument("--existing-only", action="store_true")
    args = parser.parse_args()
    try:
        result = archive_article(args.url, cfg.BASE_DIR, args.year or cfg.get_default_year(),
                                 source_file=args.source_file, reading=args.reading, existing_only=args.existing_only)
    except Exception as exc:
        parser.exit(1, f"Article archival failed: {exc}\n")
    print("DOCFLOW_ARTICLE_RESULT " + json.dumps(result))


if __name__ == "__main__":
    main()
