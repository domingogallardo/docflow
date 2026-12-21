#!/usr/bin/env python3
"""Download web articles as Markdown through Obsidian Web Clipper.

This wrapper keeps Obsidian Web Clipper as the extraction engine and adds the
small amount of orchestration docflow needs when running outside the browser:
HTML download, lightweight output validation, selector fallbacks, and queue
input from Incoming/links.txt.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from html import escape
from pathlib import Path
from typing import Any, Iterable, List, Sequence
from urllib.parse import unquote, urljoin, urlparse
from xml.etree import ElementTree

import requests
import markdown as markdown_renderer
from bs4 import BeautifulSoup

import config as cfg
import utils as U
from path_utils import unique_path
from openai_client import build_openai_client
from summary_ai import SummaryAIUpdater
from utils.original_dates import (
    ORIGINAL_PUBLISHED_AT_KEY,
    ORIGINAL_PUBLISHED_SOURCE_KEY,
    extract_original_published_date,
    extract_original_published_date_from_markdown,
)


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)
DEFAULT_CLIPPER_CLI = (
    Path(os.getenv("DOCFLOW_OBSIDIAN_CLIPPER_CLI", ""))
    if os.getenv("DOCFLOW_OBSIDIAN_CLIPPER_CLI")
    else Path.home() / "Repos-Github/obsidian-clipper/dist/cli.cjs"
)
URL_RE = re.compile(r"https?://[^\s<>\"]+")
DATA_IMAGE_RE = re.compile(r"data:image/[^)\s\"']+", re.IGNORECASE)
DEFAULT_NODE_BIN = Path("/opt/homebrew/bin/node")
DEFAULT_MIN_BODY_CHARS = 200
DEFAULT_MIN_BODY_WORDS = 40
ESCAPED_JSON_NOISE_RE = re.compile(r"\\n|\\/|\\u[0-9A-Fa-f]{4}")
ESCAPED_JSON_WRAPPER_RE = re.compile(r'^\s*\\\["')
ESCAPED_MARKDOWN_DESTINATION_RE = re.compile(r'!?\[[^\]]*\]\(\\"')
HEADER_CHARSET_RE = re.compile(r"(?:^|;)\s*charset=[\"']?([^;\"'\s]+)", re.IGNORECASE)
HTML_CHARSET_RE = re.compile(
    rb"<meta[^>]+charset=[\"']?\s*([A-Za-z0-9._:-]+)",
    re.IGNORECASE,
)
HTML_HTTP_EQUIV_CHARSET_RE = re.compile(
    rb"<meta[^>]+http-equiv=[\"']?content-type[\"']?[^>]+content=[\"'][^\"']*charset=([^;\"'\s]+)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ClipAttempt:
    """A single Obsidian Clipper template strategy."""

    name: str
    content_format: str


@dataclass(frozen=True)
class DomainRule:
    """Selector fallbacks that are known to work for a domain family."""

    host_suffix: str
    attempts: tuple[ClipAttempt, ...]


@dataclass(frozen=True)
class MarkdownQuality:
    """Basic quality signals for a generated Markdown document."""

    usable: bool
    body_chars: int
    word_count: int
    data_image_count: int
    reason: str


@dataclass(frozen=True)
class ArticleDownloadResult:
    """Result of one URL-to-Markdown download."""

    url: str
    final_url: str
    output_path: Path
    attempt_name: str
    quality: MarkdownQuality
    removed_data_images: int


CONTENT_ATTEMPT = ClipAttempt("content", "{{content}}")
MEDIUM_RSS_ATTEMPT = ClipAttempt("medium-rss", "{{selectorHtml:article|markdown}}")
MEDIUM_POST_ID_RE = re.compile(r"(?:^|[-/])([0-9a-f]{12})/?$", re.IGNORECASE)

DOMAIN_RULES: tuple[DomainRule, ...] = (
    DomainRule(
        "mailchi.mp",
        (ClipAttempt("mailchimp-newsletter", "{{selectorHtml:.mcnTextContent|markdown}}"),),
    ),
    DomainRule(
        "campaign-archive.com",
        (ClipAttempt("mailchimp-newsletter", "{{selectorHtml:.mcnTextContent|markdown}}"),),
    ),
    DomainRule(
        "huggingface.co",
        (
            ClipAttempt(
                "huggingface-blog-content",
                "{{selectorHtml:h1|markdown}}\n\n"
                "{{selectorHtml:.blog-content > .overflow-clip|markdown}}",
            ),
        ),
    ),
    DomainRule(
        "esade.edu",
        (
            ClipAttempt(
                "esade-content-text",
                "{{selectorHtml:#featuredImageHero|markdown}}\n\n"
                "{{selectorHtml:.contentText|markdown}}",
            ),
        ),
    ),
    DomainRule(
        "substack.com",
        (
            ClipAttempt(
                "substack-body-markup",
                "{{selectorHtml:.body.markup|markdown}}",
            ),
        ),
    ),
    DomainRule(
        "lesswrong.com",
        (
            ClipAttempt(
                "lesswrong-post-content",
                "{{selectorHtml:.PostsPage-postContent|markdown}}",
            ),
        ),
    ),
    DomainRule(
        "marginalrevolution.com",
        (
            ClipAttempt(
                "marginalrevolution-entry-content",
                "{{selectorHtml:h1.entry-title|markdown}}\n\n"
                "{{selectorHtml:.byline|markdown}}\n\n"
                "{{selectorHtml:.entry-content|markdown}}",
            ),
        ),
    ),
    DomainRule(
        "thenewthings.com",
        (
            ClipAttempt(
                "beehiiv-content-blocks",
                "{{selectorHtml:#content-blocks|markdown}}",
            ),
        ),
    ),
)

GENERIC_SELECTOR_ATTEMPTS: tuple[ClipAttempt, ...] = (
    ClipAttempt("article", "{{selectorHtml:article|markdown}}"),
    ClipAttempt("main-article", "{{selectorHtml:main article|markdown}}"),
    ClipAttempt("main", "{{selectorHtml:main|markdown}}"),
    ClipAttempt("role-main", "{{selectorHtml:[role=\"main\"]|markdown}}"),
    ClipAttempt("entry-content", "{{selectorHtml:.entry-content|markdown}}"),
    ClipAttempt("post-content", "{{selectorHtml:.post-content|markdown}}"),
    ClipAttempt("article-content", "{{selectorHtml:.article-content|markdown}}"),
    ClipAttempt("content-text", "{{selectorHtml:.contentText|markdown}}"),
    ClipAttempt("body-markup", "{{selectorHtml:.body.markup|markdown}}"),
    ClipAttempt("body", "{{selectorHtml:body|markdown}}"),
)


def read_urls_from_file(path: Path) -> List[str]:
    """Read URLs from a plain text queue, ignoring blank lines and comments."""
    urls: List[str] = []
    if not path.exists():
        return urls

    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = URL_RE.search(line)
        if not match:
            continue
        urls.append(match.group(0).rstrip(").,;"))
    return dedupe_urls(urls)


def dedupe_urls(urls: Iterable[str]) -> List[str]:
    """Deduplicate URLs while preserving their first-seen order."""
    seen: set[str] = set()
    ordered: List[str] = []
    for raw_url in urls:
        url = raw_url.strip()
        if not url or url in seen:
            continue
        seen.add(url)
        ordered.append(url)
    return ordered


def attempts_for_url(url: str) -> List[ClipAttempt]:
    """Return extraction attempts in the order they should be tried."""
    host = (urlparse(url).hostname or "").lower()
    attempts: List[ClipAttempt] = [CONTENT_ATTEMPT]

    for rule in DOMAIN_RULES:
        suffix = rule.host_suffix.lower()
        if host == suffix or host.endswith("." + suffix):
            attempts.extend(rule.attempts)

    attempts.extend(GENERIC_SELECTOR_ATTEMPTS)

    unique: List[ClipAttempt] = []
    seen_names: set[str] = set()
    for attempt in attempts:
        if attempt.name in seen_names:
            continue
        seen_names.add(attempt.name)
        unique.append(attempt)
    return unique


def _html_bridge_redirect_url(html: str) -> str | None:
    """Return a client-side redirect URL from lightweight bridge pages."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    if title.startswith(("http://", "https://")):
        return title

    meta = soup.find("meta", attrs={"http-equiv": re.compile("^refresh$", re.I)})
    content = meta.get("content", "") if meta else ""
    match = re.search(r"url=([^;]+)$", content, flags=re.I)
    if match:
        target = unquote(match.group(1).strip().strip("'\""))
        if target.startswith(("http://", "https://")):
            return target
    return None


def _charset_from_content_type(content_type: str | None) -> str | None:
    if not content_type:
        return None
    match = HEADER_CHARSET_RE.search(content_type)
    return match.group(1).strip() if match else None


def _charset_from_html_bytes(content: bytes) -> str | None:
    head = content[:4096]
    for pattern in (HTML_CHARSET_RE, HTML_HTTP_EQUIV_CHARSET_RE):
        match = pattern.search(head)
        if match:
            return match.group(1).decode("ascii", errors="ignore").strip()
    return None


def _decode_html_response(response: requests.Response) -> str:
    """Decode HTML without treating requests' ISO-8859-1 default as declared."""
    encodings = [
        _charset_from_content_type(response.headers.get("content-type")),
        _charset_from_html_bytes(response.content),
        response.apparent_encoding,
        "utf-8",
    ]
    tried: set[str] = set()
    for encoding in encodings:
        if not encoding:
            continue
        normalized = encoding.lower()
        if normalized in tried:
            continue
        tried.add(normalized)
        try:
            return response.content.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    return response.content.decode("utf-8", errors="replace")


def fetch_html(url: str, *, timeout: int = 30) -> tuple[str, str]:
    """Download page HTML with browser-like headers and return (html, final_url)."""
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    }
    current_url = url
    seen_urls: set[str] = set()
    for _ in range(3):
        response = requests.get(current_url, headers=headers, timeout=timeout)
        response.raise_for_status()
        html = _decode_html_response(response)

        bridge_url = _html_bridge_redirect_url(html)
        if not bridge_url or bridge_url in seen_urls:
            return html, response.url
        seen_urls.add(current_url)
        current_url = bridge_url

    return html, response.url


def _medium_rss_article(url: str) -> str | None:
    """Build a Clipper input from the matching full article in a public Medium feed."""
    parsed = urlparse(url)
    host = parsed.hostname or ""
    post_id = MEDIUM_POST_ID_RE.search(parsed.path)
    if not post_id or parsed.scheme not in {"http", "https"}:
        return None
    if host.endswith(".medium.com") and host != "www.medium.com":
        feed = f"https://{host}/feed"
    elif host in {"medium.com", "www.medium.com"}:
        path = parsed.path.strip("/").split("/")
        if len(path) != 2 or path[0] == "p":
            return None
        feed = f"https://medium.com/feed/{path[0]}"
    else:
        return None

    try:
        response = requests.get(feed, headers={"User-Agent": DEFAULT_USER_AGENT}, timeout=10)
        response.raise_for_status()
        rss = ElementTree.fromstring(response.content)
    except (requests.RequestException, ElementTree.ParseError):
        return None

    for item in rss.findall("./channel/item"):
        link = item.findtext("link", "").strip()
        item_id = MEDIUM_POST_ID_RE.search(urlparse(link).path)
        if not item_id or item_id[1].lower() != post_id[1].lower():
            continue
        title = " ".join(item.findtext("title", "").split())
        content = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded", "").strip()
        if not title or not content:
            return None

        author = item.findtext("{http://purl.org/dc/elements/1.1/}creator", "").strip()
        head = (
            f'<title>{escape(title)}</title>'
            f'<meta name="author" content="{escape(author)}">'
        )
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", ""))
        except ValueError:
            pass
        else:
            head += f'<meta property="article:published_time" content="{published.isoformat()}">'
        body = BeautifulSoup(content, "html.parser")
        for img in body.find_all("img"):
            src = urlparse(img.get("src", ""))
            if src.hostname == "medium.com" and src.path == "/_/stat":
                img.decompose()
        return f"<html><head>{head}</head><body><article>{body}</article></body></html>"
    return None


def _is_app_store_story(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.hostname == "apps.apple.com" and "/story/" in parsed.path


def _restore_app_store_images(soup: BeautifulSoup, base_url: str) -> None:
    """Give Clipper a usable img URL from Apple's responsive artwork."""
    placeholder = "https://apps.apple.com/assets/artwork/1x1.gif"
    for picture in soup.find_all("picture"):
        image = picture.find("img", recursive=False)
        if image is None or urljoin(base_url, str(image.get("src", ""))) != placeholder:
            continue
        for source in picture.find_all("source", recursive=False):
            candidates = []
            for item in str(source.get("srcset", "")).split(","):
                parts = item.split()
                if len(parts) != 2 or not re.fullmatch(r"[1-9][0-9]*w", parts[1]):
                    continue
                url = urljoin(base_url, parts[0])
                if urlparse(url).scheme in {"http", "https"}:
                    candidates.append((int(parts[1][:-1]), url))
            if candidates:
                image["src"] = max(candidates)[1]
                break


def clean_html_for_markdown(
    html: str,
    *,
    base_url: str | None = None,
    remove_data_images: bool = True,
) -> tuple[str, int]:
    """Remove non-content payloads and normalize document-relative resources."""
    soup = BeautifulSoup(html, "html.parser")
    # Server-rendered apps often embed large serialized state payloads in scripts.
    # Clipper should receive the visible document, not those transport payloads.
    for tag in soup.find_all(("script", "template")):
        tag.decompose()

    # Reader threads can be nested inside the publisher's article element.
    # Match dedicated comment markup so editorial sections titled "Comments" survive.
    comment_blocks = (
        '.comments-area, .wp-block-comments, #disqus_thread, '
        ':is(div, section)#comments:has(.comments-title, .comment-list, .commentlist, .comment-respond), '
        ':is(ol, ul):is(.comment-list, .commentlist), .comment-respond'
    )
    for tag in soup.select(comment_blocks):
        if not tag.decomposed:
            tag.decompose()

    # UI icons lose their size constraints when the publisher's CSS is gone.
    # Remove their controls before Clipper serializes SVG into Markdown (where
    # path data can also masquerade as article words). Keep editorial SVGs.
    controls = (
        'nav, button, form, [role="navigation"], [role="toolbar"], '
        '.social-links, .social-more, .share-buttons, .share-tools, .sharing-tools, '
        '.comments-button, .bookmark-button, .nav__local'
    )
    for tag in soup.select(controls):
        if tag.parent is not None:
            tag.decompose()
    for svg in soup.find_all("svg"):
        if svg.decomposed:
            continue
        if svg.get("aria-hidden") == "true" or svg.get("role") == "presentation":
            svg.decompose()

    _remove_duplicate_noscript_images(soup)

    document_base = base_url
    if base_url and soup.base:
        document_base = urljoin(base_url, str(soup.base.get("href") or ""))
    if base_url and _is_app_store_story(base_url):
        _restore_app_store_images(soup, document_base or base_url)
    removed = 0
    for img in soup.find_all("img"):
        src = img.get("src") or ""
        if remove_data_images and src.startswith("data:image"):
            # Malformed HTML can nest the rest of the article inside an img.
            # Remove the placeholder tag while retaining those descendants.
            img.unwrap()
            removed += 1
    if remove_data_images:
        # Publishers use inline one-pixel images as provisional video posters.
        # Drop only that attribute; keep the video and its original source URLs.
        for video in soup.find_all("video"):
            if str(video.get("poster") or "").lower().startswith("data:image"):
                del video["poster"]
                removed += 1
    if document_base:
        _resolve_document_urls(soup, document_base)
    return str(soup), removed


def _remove_duplicate_noscript_images(soup: BeautifulSoup) -> None:
    """Keep fallback-only images, but omit copies of nearby responsive images."""
    for fallback in soup.find_all("noscript"):
        sources: set[str] = set()
        for image in fallback.parent.find_all("img"):
            if image.find_parent("noscript") is not None:
                continue
            if image.get("src"):
                sources.add(str(image["src"]))
            for candidate in str(image.get("srcset") or "").split(","):
                parts = candidate.split()
                if parts:
                    sources.add(parts[0])
        for image in fallback.find_all("img"):
            if image.get("src") in sources:
                image.decompose()
        if not fallback.get_text(strip=True) and not fallback.find(True):
            fallback.decompose()


def _resolve_document_urls(soup: BeautifulSoup, document_base: str) -> None:
    """Resolve document-relative URLs so clipped pages work off their source site.

    Fragment-only links deliberately stay local: Clipper emits heading permalinks as
    fragments, and those should keep navigating within the saved document.
    """
    for tag in soup.find_all(True):
        for attribute in ("href", "src", "poster", "cite", "action", "data-src"):
            value = tag.get(attribute)
            if not isinstance(value, str) or not value or value.startswith("#"):
                continue
            tag[attribute] = urljoin(document_base, value)


def build_template(attempt: ClipAttempt) -> dict:
    """Build a temporary Obsidian Clipper template for an attempt."""
    return {
        "noteNameFormat": "{{title}}",
        # selectorHtml returns a JSON array, even for one matching element.
        # Join the HTML fragments before markdown conversion so quotes/escapes
        # from that transport representation never become article content.
        "noteContentFormat": re.sub(
            r"(\{\{selectorHtml:[^{}|]+)\|markdown\}\}",
            lambda match: match.group(1) + '|join:"\\n\\n"|markdown}}',
            attempt.content_format,
        ),
        "properties": [
            {"name": "source", "value": "{{url}}", "type": "text"},
            {"name": "author", "value": "{{author}}", "type": "multitext"},
        ],
    }


def resolve_node_bin(node_bin: str) -> str:
    """Resolve Node.js in cron-friendly locations as well as PATH."""
    expanded = Path(node_bin).expanduser()
    if expanded.parent != Path(".") and expanded.exists():
        return str(expanded)

    found = shutil.which(node_bin)
    if found:
        return found

    if node_bin == "node" and DEFAULT_NODE_BIN.exists():
        return str(DEFAULT_NODE_BIN)

    raise RuntimeError(f"Node.js executable not found: {node_bin}")


def run_clipper(
    *,
    clipper_cli: Path,
    node_bin: str,
    url: str,
    html_path: Path,
    template_path: Path,
    output_path: Path,
) -> None:
    """Run Obsidian Web Clipper CLI for one template attempt."""
    if not clipper_cli.exists():
        raise RuntimeError(f"Obsidian Clipper CLI not found: {clipper_cli}")
    resolved_node_bin = resolve_node_bin(node_bin)

    command = [
        resolved_node_bin,
        str(clipper_cli),
        url,
        "--template",
        str(template_path),
        "--html",
        str(html_path),
        "--output",
        str(output_path),
    ]
    completed = subprocess.run(
        command,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"Obsidian Clipper failed for {url}: {detail}")


def markdown_quality(
    markdown: str,
    *,
    min_chars: int = DEFAULT_MIN_BODY_CHARS,
    min_words: int = DEFAULT_MIN_BODY_WORDS,
) -> MarkdownQuality:
    """Decide whether generated Markdown looks like article content."""
    body = strip_frontmatter(markdown).strip()
    body_chars = len(body)
    words = re.findall(r"\w+", body, flags=re.UNICODE)
    # Documentation may mention data:image in fenced or inline code. Those are
    # examples, not embedded media; reject only occurrences outside code blocks.
    quality_html = BeautifulSoup(
        markdown_renderer.markdown(body, extensions=["fenced_code"]), "html.parser"
    )
    for code in quality_html.find_all(("pre", "code")):
        code.decompose()
    data_image_count = len(DATA_IMAGE_RE.findall(str(quality_html)))
    escaped_json_noise_count = len(ESCAPED_JSON_NOISE_RE.findall(body))
    escaped_markdown_destination_count = len(
        ESCAPED_MARKDOWN_DESTINATION_RE.findall(body)
    )

    if data_image_count:
        return MarkdownQuality(
            False,
            body_chars,
            len(words),
            data_image_count,
            "contains data:image payloads",
        )
    if body.startswith(("\\[", "[")) and escaped_json_noise_count >= 20:
        return MarkdownQuality(
            False,
            body_chars,
            len(words),
            0,
            "looks like escaped JSON instead of Markdown",
        )
    if (
        ESCAPED_JSON_WRAPPER_RE.match(body)
        and escaped_markdown_destination_count >= 2
    ):
        return MarkdownQuality(
            False,
            body_chars,
            len(words),
            0,
            "contains escaped Markdown destinations in a JSON-like wrapper",
        )
    if "childrenIDs" in body and escaped_json_noise_count >= 20:
        return MarkdownQuality(
            False,
            body_chars,
            len(words),
            0,
            "contains escaped comment JSON",
        )
    if body_chars < min_chars:
        return MarkdownQuality(False, body_chars, len(words), 0, "body too short")
    if len(words) < min_words:
        return MarkdownQuality(False, body_chars, len(words), 0, "too few words")
    return MarkdownQuality(True, body_chars, len(words), 0, "ok")


def strip_frontmatter(markdown: str) -> str:
    """Remove leading YAML frontmatter if present."""
    lines = markdown.splitlines()
    if not lines or lines[0].strip() != "---":
        return markdown
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            return "\n".join(lines[index + 1 :])
    return markdown


def original_published_metadata(html: str, markdown: str, *, url: str) -> dict[str, str]:
    """Return original publication metadata discovered during URL clipping."""
    candidate = (
        extract_original_published_date(html)
        or extract_original_published_date_from_markdown(markdown)
        or extract_original_published_date("", url=url)
    )
    if candidate is None:
        return {}
    return {
        ORIGINAL_PUBLISHED_AT_KEY: candidate.value,
        ORIGINAL_PUBLISHED_SOURCE_KEY: candidate.source,
    }


def _iter_json_ld_nodes(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        graph = value.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from _iter_json_ld_nodes(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_json_ld_nodes(item)


def _json_ld_type_matches(node: dict[str, Any], wanted: set[str]) -> bool:
    raw_type = node.get("@type")
    if isinstance(raw_type, str):
        types = {raw_type}
    elif isinstance(raw_type, list):
        types = {str(item) for item in raw_type}
    else:
        types = set()
    return bool(types & wanted)


def _author_name_from_value(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("name", "alternateName"):
            candidate = str(value.get(key) or "").strip()
            if candidate:
                return candidate
    if isinstance(value, list):
        names = [_author_name_from_value(item) for item in value]
        return ", ".join(name for name in names if name)
    return ""


def _clean_extracted_author(value: str) -> str:
    author = " ".join(value.split()).strip(" \t\r\n-|•")
    if not author:
        return ""
    lowered = author.lower()
    if lowered.startswith(("http://", "https://")):
        return ""
    if "://" in lowered or lowered in {"subscribe", "sign in"}:
        return ""
    return author


def author_metadata(html: str) -> dict[str, str]:
    """Return author metadata discovered from common article HTML hints."""
    soup = BeautifulSoup(html, "html.parser")
    article_types = {"Article", "NewsArticle", "BlogPosting", "ReportageNewsArticle"}

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text("", strip=True)
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for node in _iter_json_ld_nodes(payload):
            if not _json_ld_type_matches(node, article_types):
                continue
            author = _clean_extracted_author(_author_name_from_value(node.get("author")))
            if author:
                return {"author": author}

    meta_selectors = (
        {"name": "author"},
        {"property": "article:author"},
        {"property": "og:article:author"},
        {"name": "byl"},
        {"name": "parsely-author"},
    )
    for attrs in meta_selectors:
        tag = soup.find("meta", attrs=attrs)
        if not tag:
            continue
        author = _clean_extracted_author(str(tag.get("content") or ""))
        if author:
            return {"author": author}

    rel_author = soup.find("a", rel=lambda value: value and "author" in value)
    if rel_author:
        author = _clean_extracted_author(rel_author.get_text(" ", strip=True))
        if author:
            return {"author": author}

    return {}


def default_output_path(output_dir: Path, url: str) -> Path:
    """Build a stable, docflow-friendly filename from the URL path."""
    parsed = urlparse(url)
    raw_slug = unquote(Path(parsed.path.rstrip("/") or parsed.hostname or "article").name)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_slug).strip("-._")
    if not slug:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", parsed.netloc).strip("-._") or "article"
    if len(slug) > 140:
        slug = slug[:140].rstrip("-._")
    return unique_path(output_dir / f"clipper-{slug}.md")


def _article_sources(url: str) -> Iterable[tuple[str, str, Sequence[ClipAttempt]]]:
    """Prefer Medium's article-only feed, followed by the usual page extraction."""
    rss_article = _medium_rss_article(url)
    if rss_article:
        yield rss_article, url, (MEDIUM_RSS_ATTEMPT,)

    html, final_url = fetch_html(url)
    yield html, final_url, attempts_for_url(final_url)


def download_url_to_markdown(
    url: str,
    *,
    output_dir: Path,
    output_path: Path | None = None,
    clipper_cli: Path = DEFAULT_CLIPPER_CLI,
    node_bin: str = "node",
    keep_html_dir: Path | None = None,
    remove_data_images: bool = True,
    min_chars: int = DEFAULT_MIN_BODY_CHARS,
    min_words: int = DEFAULT_MIN_BODY_WORDS,
    source_x_post_url: str | None = None,
    tweet_weekly_week: str = "",
) -> ArticleDownloadResult:
    """Download a URL and save a validated Markdown file."""
    last_quality: MarkdownQuality | None = None
    last_attempt_name = ""

    with tempfile.TemporaryDirectory(prefix="docflow-clipper-") as tmp:
        tmp_dir = Path(tmp)
        for html, final_url, attempts in _article_sources(url):
            cleaned_html, removed_data_images = clean_html_for_markdown(
                html,
                base_url=final_url,
                remove_data_images=remove_data_images,
            )
            output_dir.mkdir(parents=True, exist_ok=True)
            destination = output_path or default_output_path(output_dir, final_url)
            destination.parent.mkdir(parents=True, exist_ok=True)
            html_path = tmp_dir / "page.html"
            html_path.write_text(cleaned_html, encoding="utf-8")

            if keep_html_dir:
                keep_html_dir.mkdir(parents=True, exist_ok=True)
                keep_target = unique_path(keep_html_dir / (destination.stem + ".html"))
                keep_target.write_text(cleaned_html, encoding="utf-8")

            for attempt in attempts:
                template_path = tmp_dir / f"{attempt.name}.json"
                attempt_output = tmp_dir / f"{attempt.name}.md"
                template_path.write_text(
                    json.dumps(build_template(attempt), ensure_ascii=False),
                    encoding="utf-8",
                )
                run_clipper(
                    clipper_cli=clipper_cli,
                    node_bin=node_bin,
                    url=final_url,
                    html_path=html_path,
                    template_path=template_path,
                    output_path=attempt_output,
                )
                markdown = attempt_output.read_text(encoding="utf-8", errors="replace")
                quality = markdown_quality(
                    markdown,
                    min_chars=min_chars,
                    min_words=min_words,
                )
                last_quality = quality
                last_attempt_name = attempt.name
                if quality.usable:
                    extra_metadata = {
                        "docflow_extractor": "obsidian-clipper",
                        "docflow_extraction_attempt": attempt.name,
                        "docflow_final_url": final_url,
                        "docflow_removed_data_images": removed_data_images,
                    }
                    extra_metadata.update(
                        original_published_metadata(html, markdown, url=final_url)
                    )
                    extra_metadata.update(author_metadata(html))
                    if attempt == MEDIUM_RSS_ATTEMPT:
                        rss_title = BeautifulSoup(html, "html.parser").title.get_text()
                        front_matter, body = U.split_front_matter(markdown)
                        front_matter["title"] = rss_title
                        heading = re.sub(r"([\\`*_{}\[\]#])", r"\\\1", escape(rss_title, quote=False))
                        markdown = U.front_matter_block(front_matter) + f"# {heading}\n\n{body.lstrip()}"
                        if extra_metadata.get(ORIGINAL_PUBLISHED_SOURCE_KEY) == "meta:property=article:published_time":
                            extra_metadata[ORIGINAL_PUBLISHED_SOURCE_KEY] = "rss:pubDate"
                    if url.rstrip("/") != final_url.rstrip("/"):
                        extra_metadata["docflow_original_url"] = url
                    if _is_app_store_story(final_url):
                        extra_metadata["docflow_post_url"] = final_url
                    if source_x_post_url and source_x_post_url.startswith(
                        ("http://", "https://")
                    ):
                        extra_metadata["tweet_url"] = source_x_post_url
                        if tweet_weekly_week:
                            extra_metadata["tweet_weekly_week"] = tweet_weekly_week
                    markdown = U.enrich_markdown_metadata(
                        markdown,
                        source_url=final_url,
                        extra=extra_metadata,
                    )
                    if attempt == MEDIUM_RSS_ATTEMPT:
                        markdown = U.upsert_front_matter(markdown, {"docflow_post_url": final_url})
                    markdown = SummaryAIUpdater(
                        build_openai_client(cfg.OPENAI_KEY)
                    ).add_summary_to_markdown(markdown)
                    destination.write_text(markdown, encoding="utf-8")
                    return ArticleDownloadResult(
                        url=url,
                        final_url=final_url,
                        output_path=destination,
                        attempt_name=attempt.name,
                        quality=quality,
                        removed_data_images=removed_data_images,
                    )

    raise RuntimeError(
        f"No usable Markdown extracted from {url}; "
        f"last attempt={last_attempt_name}, reason={last_quality.reason if last_quality else 'unknown'}"
    )


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download web URLs as Markdown into docflow Incoming."
    )
    parser.add_argument("urls", nargs="*", help="URL(s) to download")
    parser.add_argument(
        "--links-file",
        type=Path,
        help=(
            "Plain text file with one or more URLs. Defaults to Incoming/links.txt "
            "when no URL is passed. This low-level command does not mutate the file."
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=cfg.INCOMING,
        help="Directory where Markdown files are written. Defaults to BASE_DIR/Incoming.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Output path for a single URL.",
    )
    parser.add_argument(
        "--clipper-cli",
        type=Path,
        default=DEFAULT_CLIPPER_CLI,
        help="Path to Obsidian Web Clipper dist/cli.cjs.",
    )
    parser.add_argument(
        "--node-bin",
        default=os.getenv("NODE_BIN", "node"),
        help="Node.js executable to run the clipper CLI.",
    )
    parser.add_argument(
        "--keep-html-dir",
        type=Path,
        help="Optional directory where cleaned HTML snapshots are kept for debugging.",
    )
    parser.add_argument(
        "--keep-data-images",
        action="store_true",
        help="Keep inline data:image payloads instead of removing them before conversion.",
    )
    parser.add_argument(
        "--min-chars",
        type=int,
        default=DEFAULT_MIN_BODY_CHARS,
        help="Minimum Markdown body characters required before accepting an attempt.",
    )
    parser.add_argument(
        "--min-words",
        type=int,
        default=DEFAULT_MIN_BODY_WORDS,
        help="Minimum Markdown body words required before accepting an attempt.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    urls = dedupe_urls(args.urls)
    output_dir = args.output_dir.expanduser()
    output_path = args.output.expanduser() if args.output else None
    keep_html_dir = args.keep_html_dir.expanduser() if args.keep_html_dir else None

    links_file = args.links_file
    if not urls:
        links_file = (links_file or cfg.INCOMING / "links.txt").expanduser()
        urls = read_urls_from_file(links_file)
        if not urls:
            print(f"No URLs found in {links_file}")
            return 0

    if args.output and len(urls) != 1:
        raise SystemExit("--output can only be used with a single URL")

    failures = 0
    for url in urls:
        try:
            result = download_url_to_markdown(
                url,
                output_dir=output_dir,
                output_path=output_path,
                clipper_cli=args.clipper_cli.expanduser(),
                node_bin=args.node_bin,
                keep_html_dir=keep_html_dir,
                remove_data_images=not args.keep_data_images,
                min_chars=args.min_chars,
                min_words=args.min_words,
            )
        except Exception as exc:
            failures += 1
            print(f"Error processing {url}: {exc}")
            continue

        print(
            "Saved Markdown: "
            f"{result.output_path} "
            f"(attempt={result.attempt_name}, "
            f"words={result.quality.word_count}, "
            f"removed_data_images={result.removed_data_images})"
        )

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
