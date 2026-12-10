"""Shared display names, summaries and assets for library listings."""
from pathlib import Path
from typing import NamedTuple
import html

from utils.markdown_utils import TWEET_TITLE_PREFIX, split_front_matter
from utils.site_paths import static_asset_url


class ArticlePreview(NamedTuple):
    name: str
    summary: str


def preview_for_path(path: Path) -> ArticlePreview:
    """Read the display name and saved summary from a document's sidecar."""
    md_path = path if path.suffix.lower() == ".md" else path.with_suffix(".md")
    try:
        meta, _ = split_front_matter(md_path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ArticlePreview(path.name, "")
    name = path.name
    if meta.get("title", "").startswith(TWEET_TITLE_PREFIX) and not name.startswith(TWEET_TITLE_PREFIX):
        name = TWEET_TITLE_PREFIX + name
    return ArticlePreview(name, meta.get("docflow_summary", "").strip())


def preview_attributes(summary: str) -> str:
    return f' data-dg-summary="{html.escape(summary, quote=True)}"' if summary else ""


def listing_head() -> str:
    return (
        '<link rel="stylesheet" href="/assets/article-reading/listings.css">'
        f'<link rel="stylesheet" href="{static_asset_url("article-preview.css")}">'
        f'<script src="{static_asset_url("article-preview.js")}" defer></script>'
    )
