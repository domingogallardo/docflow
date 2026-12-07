import re
import html
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping
from uuid import uuid4

TWEET_TITLE_PREFIX = "🐦 "

_FRONT_MATTER_KEYS = {
    "docflow_id": "docflow-id",
    "docflow_markdown_path": "docflow-markdown-path",
    "docflow_html_path": "docflow-html-path",
    "docflow_pdf_path": "docflow-pdf-path",
    "docflow_render_status": "docflow-render-status",
    "source": "docflow-source",
    "source_url": "docflow-source-url",
    "source_name": "docflow-source-name",
    "title": "docflow-title",
    "docflow_source_type": "docflow-source-type",
    "docflow_ingested_at": "docflow-ingested-at",
    "docflow_html_generated_at": "docflow-html-generated-at",
    "docflow_extractor": "docflow-extractor",
    "docflow_extraction_attempt": "docflow-extraction-attempt",
    "docflow_final_url": "docflow-final-url",
    "docflow_original_url": "docflow-original-url",
    "docflow_post_url": "docflow-post-url",
    "docflow_original_published_at": "docflow-original-published-at",
    "docflow_original_published_source": "docflow-original-published-source",
    "docflow_word_count": "docflow-word-count",
    "docflow_body_chars": "docflow-body-chars",
    "docflow_summary": "docflow-summary",
    "docflow_last_read": "docflow-last-read",
    "docflow_removed_data_images": "docflow-removed-data-images",
    "podcast_show": "docflow-podcast-show",
    "podcast_episode_title": "docflow-podcast-episode-title",
    "podcast_publish_date": "docflow-podcast-publish-date",
    "podcast_export_date": "docflow-podcast-export-date",
    "tweet_url": "docflow-tweet-url",
    "tweet_id": "docflow-tweet-id",
    "tweet_author": "docflow-tweet-author",
    "tweet_author_name": "docflow-tweet-author-name",
    "tweet_capture_source": "docflow-tweet-capture-source",
    "tweet_content_type": "docflow-tweet-content-type",
    "tweet_posted_kind": "docflow-tweet-posted-kind",
    "tweet_thread": "docflow-tweet-thread",
    "tweet_thread_count": "docflow-tweet-thread-count",
    "tweet_reply_to_url": "docflow-tweet-reply-to-url",
    "tweet_reply_context_included": "docflow-tweet-reply-context-included",
    "tweet_conversation_count": "docflow-tweet-conversation-count",
    "tweet_link_card_domain": "docflow-tweet-link-card-domain",
    "tweet_link_card_title": "docflow-tweet-link-card-title",
    "tweet_link_card_description": "docflow-tweet-link-card-description",
    "tweet_link_card_image": "docflow-tweet-link-card-image",
    "tweet_link_card_url": "docflow-tweet-link-card-url",
}

_REMOVED_IMPORTED_FRONT_MATTER_KEYS = frozenset({"description", "tags"})
_LINK_CARD_HEADING_RE = re.compile(r"^\\?####\s+Link card\s*$", re.IGNORECASE)
_LINK_CARD_CALLOUT_RE = re.compile(r"^>\s*\[!link-card\]\s*$", re.IGNORECASE)
_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_MARKDOWN_LINK_RE = re.compile(r"^\[(?P<title>[^\]]+)\]\((?P<url>https?://[^)]+)\)$")
_MARKDOWN_BOLD_LINK_RE = re.compile(
    r"^\*\*\[(?P<title>[^\]]+)\]\((?P<url>https?://[^)]+)\)\*\*$"
)
_MARKDOWN_IMAGE_LINK_RE = re.compile(
    r"^\[!\[[^\]]*\]\((?P<image>https?://[^)]+)\)\]\((?P<url>https?://[^)]+)\)$"
)

_DOCFLOW_LINK_CARD_CSS = (
    ".docflow-link-card {"
    " display: flex;"
    " gap: 12px;"
    " align-items: stretch;"
    " max-width: 680px;"
    " margin: 14px 0;"
    " padding: 10px;"
    " border: 1px solid #d6d9de;"
    " border-radius: 10px;"
    " background: #f8fafc;"
    " box-sizing: border-box;"
    "}\n"
    ".docflow-link-card__image-link,"
    " .docflow-link-card__image {"
    " flex: 0 0 88px;"
    " width: 88px;"
    " min-height: 72px;"
    " border-radius: 8px;"
    " overflow: hidden;"
    " background: #e5e7eb;"
    "}\n"
    ".docflow-link-card__image {"
    " display: block;"
    " height: 100%;"
    " object-fit: cover;"
    "}\n"
    ".docflow-link-card__body {"
    " min-width: 0;"
    " display: flex;"
    " flex-direction: column;"
    " justify-content: center;"
    " gap: 4px;"
    "}\n"
    ".docflow-link-card__domain {"
    " color: #6b7280;"
    " font-size: 0.85rem;"
    " line-height: 1.25;"
    "}\n"
    ".docflow-link-card__title {"
    " color: #111827;"
    " font-weight: 650;"
    " line-height: 1.3;"
    " text-decoration: none;"
    " overflow-wrap: anywhere;"
    "}\n"
    ".docflow-link-card__title:hover { text-decoration: underline; }\n"
    ".docflow-link-card__description {"
    " color: #374151;"
    " font-size: 0.92rem;"
    " line-height: 1.35;"
    " margin: 0;"
    "}\n"
)


def link_card_html(
    *,
    domain: str | None = None,
    title: str | None = None,
    description: str | None = None,
    image_url: str | None = None,
    url: str | None = None,
) -> str:
    """Return a compact HTML preview for an X link-card."""
    safe_url = html.escape(url or "", quote=True)
    safe_title = html.escape(title or "", quote=False)
    safe_domain = html.escape(domain or "", quote=False)
    safe_description = html.escape(description or "", quote=False)
    safe_image_url = html.escape(image_url or "", quote=True)

    chunks = ['<div class="docflow-link-card">']
    if safe_image_url:
        image = (
            f'<img class="docflow-link-card__image" src="{safe_image_url}" '
            'alt="" loading="lazy">'
        )
        if safe_url:
            chunks.append(
                f'<a class="docflow-link-card__image-link" href="{safe_url}" '
                f'target="_blank" rel="noopener">{image}</a>'
            )
        else:
            chunks.append(image)

    chunks.append('<div class="docflow-link-card__body">')
    if safe_title:
        if safe_url:
            chunks.append(
                f'<a class="docflow-link-card__title" href="{safe_url}" '
                f'target="_blank" rel="noopener">{safe_title}</a>'
            )
        else:
            chunks.append(f'<div class="docflow-link-card__title">{safe_title}</div>')
    elif safe_url:
        chunks.append(
            f'<a class="docflow-link-card__title" href="{safe_url}" '
            f'target="_blank" rel="noopener">{safe_url}</a>'
        )
    if safe_domain:
        chunks.append(f'<div class="docflow-link-card__domain">{safe_domain}</div>')
    if safe_description:
        chunks.append(f'<p class="docflow-link-card__description">{safe_description}</p>')
    chunks.extend(["</div>", "</div>"])
    return "".join(chunks)


def link_card_markdown(
    *,
    domain: str | None = None,
    title: str | None = None,
    description: str | None = None,
    image_url: str | None = None,
    url: str | None = None,
) -> str:
    """Return a Markdown-friendly representation for an X link-card."""
    lines = ["> [!link-card]"]
    if image_url and url:
        lines.append(f"> [![Link preview]({image_url})]({url})")
    elif image_url:
        lines.append(f"> ![Link preview]({image_url})")

    if title and url:
        lines.append(f"> **[{_escape_markdown_link_text(title)}]({url})**")
    elif title:
        lines.append(f"> **{_escape_markdown_text(title)}**")
    elif url:
        lines.append(f"> {url}")
    if domain:
        lines.append(f"> {domain}")
    if description:
        lines.append(f"> {description}")
    return "\n".join(lines)


def _escape_markdown_link_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def _escape_markdown_text(text: str) -> str:
    return _escape_markdown_link_text(text).replace("*", "\\*")


def normalize_docflow_link_cards(md_text: str) -> str:
    """Convert Markdown link-card sections into styled HTML cards."""
    lines = md_text.splitlines()
    normalized: list[str] = []
    index = 0

    while index < len(lines):
        line = lines[index]
        if _LINK_CARD_CALLOUT_RE.match(line.strip()):
            card_lines: list[str] = []
            cursor = index + 1
            while cursor < len(lines):
                candidate = lines[cursor]
                if not candidate.strip():
                    break
                if not candidate.lstrip().startswith(">"):
                    break
                card_lines.append(candidate.lstrip()[1:].strip())
                cursor += 1

            card = _parse_markdown_link_card_lines(card_lines)
            if not any(card.values()):
                normalized.append(line)
                index += 1
                continue

            normalized.append(link_card_html(**card))
            index = cursor
            continue

        if not _LINK_CARD_HEADING_RE.match(line.strip()):
            normalized.append(line)
            index += 1
            continue

        cursor = index + 1
        while cursor < len(lines) and not lines[cursor].strip():
            cursor += 1

        card_lines: list[str] = []
        while cursor < len(lines):
            candidate = lines[cursor].strip()
            if not candidate:
                break
            if candidate == "---" or _MARKDOWN_HEADING_RE.match(candidate):
                break
            card_lines.append(candidate)
            cursor += 1

        card = _parse_legacy_link_card_lines(card_lines)
        if not any(card.values()):
            normalized.append(line)
            index += 1
            continue

        normalized.append(link_card_html(**card))
        index = cursor

    trailing_newline = "\n" if md_text.endswith("\n") else ""
    return "\n".join(normalized) + trailing_newline


def _parse_markdown_link_card_lines(lines: list[str]) -> dict[str, str | None]:
    card: dict[str, str | None] = {
        "domain": None,
        "title": None,
        "description": None,
        "image_url": None,
        "url": None,
    }
    description_lines: list[str] = []

    for line in lines:
        image_match = _MARKDOWN_IMAGE_LINK_RE.match(line)
        if image_match:
            card["image_url"] = image_match.group("image")
            card["url"] = card["url"] or image_match.group("url")
            continue

        bold_link_match = _MARKDOWN_BOLD_LINK_RE.match(line)
        if bold_link_match:
            card["title"] = bold_link_match.group("title")
            card["url"] = card["url"] or bold_link_match.group("url")
            continue

        link_match = _MARKDOWN_LINK_RE.match(line)
        if link_match:
            title = link_match.group("title")
            url = link_match.group("url")
            card["url"] = card["url"] or url
            if title != url:
                card["title"] = card["title"] or title
            continue

        if line.startswith("!["):
            link_match = re.match(r"^!\[[^\]]*\]\((?P<image>https?://[^)]+)\)$", line)
            if link_match:
                card["image_url"] = link_match.group("image")
                continue

        if card["domain"] is None and re.match(r"^[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}$", line):
            card["domain"] = line
            continue

        if line.startswith(("http://", "https://")):
            card["url"] = card["url"] or line
            continue

        if line:
            description_lines.append(line)

    if description_lines:
        card["description"] = " ".join(description_lines)
    return card


def _parse_legacy_link_card_lines(lines: list[str]) -> dict[str, str | None]:
    card: dict[str, str | None] = {
        "domain": None,
        "title": None,
        "description": None,
        "image_url": None,
        "url": None,
    }

    for line in lines:
        link_match = _MARKDOWN_LINK_RE.match(line)
        if link_match:
            card["title"] = link_match.group("title")
            card["url"] = link_match.group("url")
            continue

        if ":" not in line:
            if card["title"] is None:
                card["title"] = line
            continue

        key, value = line.split(":", 1)
        value = value.strip()
        lowered = key.strip().lower()
        if lowered == "domain":
            card["domain"] = value
        elif lowered == "description":
            card["description"] = value
        elif lowered == "image":
            image_link = _MARKDOWN_LINK_RE.match(value)
            card["image_url"] = image_link.group("url") if image_link else value
        elif lowered == "url":
            url_link = _MARKDOWN_LINK_RE.match(value)
            card["url"] = url_link.group("url") if url_link else value

    return card


def split_front_matter(md_text: str) -> tuple[dict[str, str], str]:
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, md_text

    front_lines: list[str] = []
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            meta = _parse_front_matter(front_lines)
            if not meta:
                return {}, md_text
            body = "\n".join(lines[idx + 1 :])
            if md_text.endswith("\n") and not body.endswith("\n"):
                body += "\n"
            return meta, body
        front_lines.append(lines[idx])

    return {}, md_text


def _parse_front_matter(lines: list[str]) -> dict[str, str]:
    meta: dict[str, str] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        if ":" not in line:
            index += 1
            continue
        key, raw = line.split(":", 1)
        key = key.strip()
        value = raw.strip()
        if not key:
            index += 1
            continue
        if value.startswith('"') and value.endswith('"') and len(value) >= 2:
            value = (
                value[1:-1]
                .replace("\\r", "\r")
                .replace("\\n", "\n")
                .replace('\\"', '"')
                .replace("\\\\", "\\")
            )
        elif value.startswith("'") and value.endswith("'") and len(value) >= 2:
            value = value[1:-1]
        elif value == "":
            list_values: list[str] = []
            lookahead = index + 1
            while lookahead < len(lines):
                next_line = lines[lookahead]
                if _line_key(next_line):
                    break
                item = next_line.strip()
                if item.startswith("-"):
                    item = item[1:].strip()
                    if len(item) >= 2 and item[0] == item[-1] and item[0] in {'"', "'"}:
                        item = item[1:-1]
                    if item:
                        list_values.append(item)
                elif item:
                    break
                lookahead += 1
            if list_values:
                value = ", ".join(list_values)
                index = lookahead - 1
        if value:
            meta[key] = value
        index += 1
    return meta


def _format_front_matter_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)

    text = str(value)
    if text == "":
        return '""'

    plain_pattern = re.compile(r"^[A-Za-z0-9_@./:+%?&=#, -]+$")
    needs_quotes = (
        text != text.strip()
        or "\n" in text
        or '"' in text
        or "\\" in text
        or bool(re.search(r":\s|\s#", text))
        or text.startswith(("-", "{", "}", "[", "]", "&", "*", "!", "|", ">", "%", "@", "`"))
        or text.lower() in {"true", "false", "null", "yes", "no", "on", "off"}
        or not plain_pattern.match(text)
    )
    if not needs_quotes:
        return text

    escaped = (
        text.replace("\\", "\\\\")
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace('"', '\\"')
    )
    return f'"{escaped}"'


def _serialize_front_matter(meta: Mapping[str, object]) -> str:
    lines = ["---"]
    for key, value in meta.items():
        if value is None:
            continue
        lines.append(f"{key}: {_format_front_matter_value(value)}")
    lines.append("---")
    return "\n".join(lines)


def front_matter_block(meta: Mapping[str, object]) -> str:
    """Serialize a YAML front matter block followed by one blank line."""
    return _serialize_front_matter(meta) + "\n\n"


def _front_matter_bounds(md_text: str) -> tuple[dict[str, str], list[str], str] | None:
    lines = md_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None

    front_lines: list[str] = []
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            body = "\n".join(lines[idx + 1 :])
            if md_text.endswith("\n") and not body.endswith("\n"):
                body += "\n"
            return _parse_front_matter(front_lines), front_lines, body
        front_lines.append(lines[idx])
    return None


def _line_key(line: str) -> str:
    match = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_-]*)\s*:", line)
    return match.group(1) if match else ""


def remove_front_matter_keys(md_text: str, keys: set[str] | frozenset[str]) -> str:
    """Remove selected top-level front matter keys, including YAML continuation lines."""
    if not keys:
        return md_text

    bounds = _front_matter_bounds(md_text)
    if bounds is None:
        return md_text

    _, front_lines, body = bounds
    filtered_lines: list[str] = []
    index = 0

    while index < len(front_lines):
        line = front_lines[index]
        key = _line_key(line)
        if key and key in keys:
            index += 1
            while index < len(front_lines):
                next_line = front_lines[index]
                next_key = _line_key(next_line)
                if next_key:
                    break
                if next_line.startswith((" ", "\t")) or next_line.strip() == "":
                    index += 1
                    continue
                break
            continue

        filtered_lines.append(line)
        index += 1

    front = "\n".join(["---", *filtered_lines, "---"])
    return f"{front}\n\n{body.lstrip()}"


def upsert_front_matter(
    md_text: str,
    values: Mapping[str, object],
    *,
    defaults: Mapping[str, object] | None = None,
) -> str:
    """Insert or update leading YAML front matter while preserving key order."""
    bounds = _front_matter_bounds(md_text)
    if bounds is None:
        front_lines: list[str] = []
        parsed: dict[str, str] = {}
        body = md_text.lstrip("\n")
    else:
        parsed, front_lines, body = bounds

    defaults = defaults or {}
    applied: set[str] = set()
    new_front_lines: list[str] = []

    for line in front_lines:
        key = _line_key(line)
        if key in values and values[key] not in (None, ""):
            new_front_lines.append(f"{key}: {_format_front_matter_value(values[key])}")
            applied.add(key)
            continue
        if (
            key in defaults
            and defaults[key] not in (None, "")
            and str(parsed.get(key, "")).strip() == ""
        ):
            new_front_lines.append(f"{key}: {_format_front_matter_value(defaults[key])}")
            applied.add(key)
            continue
        if key:
            applied.add(key)
        new_front_lines.append(line)

    for mapping, overwrite in ((defaults, False), (values, True)):
        for key, value in mapping.items():
            if value is None or value == "":
                continue
            if key in applied:
                continue
            if not overwrite and str(parsed.get(key, "")).strip() != "":
                continue
            new_front_lines.append(f"{key}: {_format_front_matter_value(value)}")
            applied.add(key)

    front = "\n".join(["---", *new_front_lines, "---"])
    return f"{front}\n\n{body.lstrip()}"


def extract_markdown_title(md_text: str) -> str:
    """Return the first H1 title from Markdown text, ignoring front matter."""
    _, body = split_front_matter(md_text)
    for line in body.splitlines():
        match = re.match(r"^#\s+(.+?)\s*$", line)
        if match:
            return match.group(1).strip()
    return ""


def markdown_body_stats(md_text: str) -> dict[str, int]:
    """Return simple body-only stats suitable for front matter."""
    _, body = split_front_matter(md_text)
    words = re.findall(r"\w+", body, flags=re.UNICODE)
    return {
        "docflow_body_chars": len(body.strip()),
        "docflow_word_count": len(words),
    }


def first_markdown_http_url(md_text: str) -> str:
    """Return the first HTTP(S) URL from the Markdown body."""
    _, body = split_front_matter(md_text)
    pattern = re.compile(r"\]\((https?://[^)\s]+)\)|(?<!\()(?P<bare>https?://[^\s<>)]+)")
    for match in pattern.finditer(body):
        url = (match.group(1) or match.group("bare") or "").rstrip(".,;:")
        if url.startswith(("http://", "https://")):
            return url
    return ""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def infer_source_type(meta: Mapping[str, str], source_url: str | None = None) -> str:
    source = str(meta.get("source", "")).strip().lower()
    if source in {"tweet", "podcast"}:
        return source
    candidate = source_url or str(meta.get("source_url", "")).strip() or source
    if candidate.startswith(("http://", "https://")):
        return "web"
    return "markdown"


def _has_docflow_metadata(meta: Mapping[str, str]) -> bool:
    return any(key.startswith("docflow_") for key in meta)


def enrich_markdown_metadata(
    md_text: str,
    *,
    source_url: str | None = None,
    title: str | None = None,
    extra: Mapping[str, object] | None = None,
    now: str | None = None,
) -> str:
    """Add canonical docflow metadata and drop imported fields Docflow does not use."""
    md_text = remove_front_matter_keys(md_text, _REMOVED_IMPORTED_FRONT_MATTER_KEYS)
    meta, _ = split_front_matter(md_text)
    candidate_source = str(meta.get("source", "")).strip()
    effective_source_url = source_url
    if not effective_source_url and candidate_source.startswith(("http://", "https://")):
        effective_source_url = candidate_source
    source_type = infer_source_type(meta, effective_source_url)
    post_url = ""
    if source_type == "web":
        post_url = str(meta.get("docflow_post_url", "")).strip()
        if not post_url:
            post_url = first_markdown_http_url(md_text) or effective_source_url or ""

    defaults: dict[str, object] = {
        "title": title or extract_markdown_title(md_text),
        "source_url": effective_source_url or "",
        "docflow_source_type": source_type,
        "docflow_post_url": post_url,
    }
    if not _has_docflow_metadata(meta):
        defaults["docflow_ingested_at"] = now or utc_now_iso()
    values: dict[str, object] = {}
    values.update(markdown_body_stats(md_text))
    if extra:
        values.update(extra)

    return upsert_front_matter(md_text, values, defaults=defaults)


def front_matter_meta_tags(meta: dict[str, str]) -> str:
    tags: list[str] = []
    for key, meta_name in _FRONT_MATTER_KEYS.items():
        if key not in meta:
            continue
        value = html.escape(str(meta[key]), quote=True)
        tags.append(f'<meta name="{meta_name}" content="{value}">')
    return "\n".join(tags) + ("\n" if tags else "")


def _relative_docflow_path(path: Path, base_dir: Path | None) -> str:
    candidate = Path(path)
    if base_dir is None:
        return candidate.as_posix()
    try:
        return candidate.resolve().relative_to(Path(base_dir).resolve()).as_posix()
    except ValueError:
        return candidate.as_posix()


def update_html_meta_tags(html_path: Path, meta: Mapping[str, object]) -> None:
    """Upsert supported docflow metadata tags into an HTML document."""
    from bs4 import BeautifulSoup

    html_text = html_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(html_text, "html.parser")

    if soup.html is None:
        html_tag = soup.new_tag("html")
        html_tag.extend(list(soup.contents))
        soup.clear()
        soup.append(html_tag)

    head = soup.head
    if head is None:
        head = soup.new_tag("head")
        soup.html.insert(0, head)

    title = str(meta.get("title") or "")
    if title.startswith(TWEET_TITLE_PREFIX):
        title_tag = head.title
        if title_tag is None:
            title_tag = soup.new_tag("title")
            head.append(title_tag)
        title_tag.string = title

    for key, meta_name in _FRONT_MATTER_KEYS.items():
        if key not in meta or meta[key] in (None, ""):
            continue
        tags = head.find_all("meta", attrs={"name": meta_name})
        tag = tags[0] if tags else soup.new_tag("meta")
        tag["name"] = meta_name
        tag["content"] = str(meta[key])
        if not tags:
            head.append(tag)
        for duplicate in tags[1:]:
            duplicate.decompose()

    output_html = str(soup).replace("<br/>", "<br>").replace("<br />", "<br>")
    html_path.write_text(output_html, encoding="utf-8")


def sync_markdown_html_pair_metadata(
    md_path: Path,
    html_path: Path,
    *,
    base_dir: Path | None = None,
) -> None:
    """Store reciprocal Markdown/HTML identity metadata in both files."""
    if not md_path.exists() or not html_path.exists():
        return

    md_text = md_path.read_text(encoding="utf-8", errors="replace")
    meta, _ = split_front_matter(md_text)
    docflow_id = (meta.get("docflow_id") or "").strip() or str(uuid4())
    relation_meta = {
        "docflow_id": docflow_id,
        "docflow_markdown_path": _relative_docflow_path(md_path, base_dir),
        "docflow_html_path": _relative_docflow_path(html_path, base_dir),
        "docflow_render_status": "paired_html",
    }

    updated_md = upsert_front_matter(md_text, relation_meta)
    if updated_md != md_text:
        md_path.write_text(updated_md, encoding="utf-8")
        meta, _ = split_front_matter(updated_md)
    else:
        meta = {**meta, **relation_meta}

    update_html_meta_tags(html_path, meta)


def sync_markdown_only_metadata(
    md_path: Path,
    *,
    base_dir: Path | None = None,
) -> None:
    """Store identity metadata for Markdown files without an associated HTML file."""
    if not md_path.exists():
        return

    original_md_text = md_path.read_text(encoding="utf-8", errors="replace")
    md_text = remove_front_matter_keys(original_md_text, {"docflow_html_path"})
    meta, _ = split_front_matter(md_text)
    docflow_id = (meta.get("docflow_id") or "").strip() or str(uuid4())
    markdown_meta = {
        "docflow_id": docflow_id,
        "docflow_markdown_path": _relative_docflow_path(md_path, base_dir),
        "docflow_render_status": "markdown_only",
    }

    updated_md = upsert_front_matter(md_text, markdown_meta)
    if updated_md != original_md_text:
        md_path.write_text(updated_md, encoding="utf-8")


def ensure_pdf_sidecar_markdown(
    pdf_path: Path,
    *,
    base_dir: Path | None = None,
    now: str | None = None,
    title: str | None = None,
    source_url: str | None = None,
) -> Path:
    """Create or complete a same-stem Markdown sidecar for a PDF."""
    pdf_path = Path(pdf_path)
    md_path = pdf_path.with_suffix(".md")
    existed = md_path.exists()
    original_stat = md_path.stat() if existed else None
    title = title or pdf_path.stem

    if not existed:
        md_path.write_text(f"# {title}\n\nAssociated PDF: `{pdf_path.name}`\n", encoding="utf-8")

    md_text = md_path.read_text(encoding="utf-8", errors="replace")
    pdf_meta = {
        "docflow_source_type": "pdf",
        "docflow_pdf_path": _relative_docflow_path(pdf_path, base_dir),
    }
    defaults = {
        "title": title,
        "source": "pdf",
    }
    if source_url:
        defaults["source_url"] = source_url
    if not existed:
        defaults["docflow_ingested_at"] = now or utc_now_iso()
    updated_md = upsert_front_matter(
        md_text,
        pdf_meta,
        defaults=defaults,
    )
    if updated_md != md_text:
        md_path.write_text(updated_md, encoding="utf-8")
    sync_markdown_only_metadata(md_path, base_dir=base_dir)
    if original_stat is not None:
        os.utime(md_path, (original_stat.st_atime, original_stat.st_mtime))
    return md_path


def update_markdown_docflow_last_read(
    md_path: Path,
    docflow_last_read: str,
    *,
    html_path: Path | None = None,
) -> bool:
    """Update docflow_last_read in Markdown and mirror it to associated HTML meta tags."""
    if not md_path.exists() or not str(docflow_last_read).strip():
        return False

    md_text = md_path.read_text(encoding="utf-8", errors="replace")
    updated_md = upsert_front_matter(md_text, {"docflow_last_read": docflow_last_read})
    changed = updated_md != md_text
    if changed:
        md_path.write_text(updated_md, encoding="utf-8")

    target_html = html_path if html_path is not None else md_path.with_suffix(".html")
    if target_html.exists():
        meta, _ = split_front_matter(updated_md if changed else md_text)
        original_html_stat = target_html.stat()
        update_html_meta_tags(target_html, meta)
        os.utime(target_html, (original_html_stat.st_atime, original_html_stat.st_mtime))

    return changed


def sync_markdown_html_pairs_metadata(
    paths: list[Path],
    *,
    base_dir: Path | None = None,
) -> None:
    """Sync reciprocal metadata for every Markdown/HTML pair in a path list."""
    by_stem: dict[tuple[Path, str], dict[str, Path]] = {}
    for raw_path in paths:
        path = Path(raw_path)
        suffix = path.suffix.lower()
        if suffix not in {".md", ".html", ".htm"}:
            continue
        group = by_stem.setdefault((path.parent, path.stem), {})
        if suffix == ".md":
            group["md"] = path
        elif suffix in {".html", ".htm"}:
            group["html"] = path

    for group in by_stem.values():
        md_path = group.get("md")
        html_path = group.get("html")
        if md_path and html_path:
            sync_markdown_html_pair_metadata(md_path, html_path, base_dir=base_dir)


def original_source_link_html(meta: dict[str, str]) -> str:
    """Render a visible original-source link for external clipped articles."""
    source = (meta.get("source_url") or meta.get("source", "")).strip()
    if not source.startswith(("http://", "https://")):
        return ""

    escaped_source = html.escape(source, quote=True)
    return (
        '<p class="docflow-original-link">'
        f'Original link: <a href="{escaped_source}" target="_blank" '
        f'rel="noopener">{escaped_source}</a>'
        "</p>\n"
    )


def source_x_post_link_html(meta: dict[str, str]) -> str:
    """Render the X post that led docflow to a clipped article."""
    source_type = (meta.get("docflow_source_type") or "").strip().lower()
    if source_type and source_type != "web":
        return ""
    source = (meta.get("source") or "").strip().lower()
    if source == "tweet":
        return ""
    tweet_url = (meta.get("tweet_url") or "").strip()
    if not tweet_url.startswith(("http://", "https://")):
        return ""

    escaped_url = html.escape(tweet_url, quote=True)
    return (
        '<p class="docflow-source-x-post">'
        f'Source X post: <a href="{escaped_url}" target="_blank" '
        f'rel="noopener">{escaped_url}</a>'
        "</p>\n"
    )


def _clean_author_name(value: str) -> str:
    value = value.strip()
    if value.startswith("[[") and value.endswith("]]"):
        value = value[2:-2].strip()
    if "|" in value:
        value = value.split("|", 1)[1].rstrip("]").strip()
    return value


def author_html(meta: dict[str, str]) -> str:
    """Render a visible author line when Markdown front matter provides one."""
    raw_author = (meta.get("author") or "").strip()
    if not raw_author:
        return ""

    authors = [
        _clean_author_name(part)
        for part in re.split(r"\s*,\s*", raw_author)
        if _clean_author_name(part)
    ]
    if not authors:
        return ""

    escaped_author = html.escape(", ".join(authors))
    return f'<p class="docflow-author">By {escaped_author}</p>\n'


def clean_duplicate_markdown_links(text: str) -> str:
    """Clean Markdown links where the text and URL are identical."""
    duplicate_link_pattern = r'\[(https?://[^\]]+)\]\(\1\)'

    def replace_duplicate_link(match):
        url = match.group(1)
        try:
            from urllib.parse import urlparse
            parsed = urlparse(url)
            domain = parsed.netloc
            path = parsed.path
            if len(path) > 30:
                path = path[:27] + "..."
            display_text = f"{domain}{path}"
            return f'[{display_text}]({url})'
        except Exception:
            return f'[View link]({url})'

    return re.sub(duplicate_link_pattern, replace_duplicate_link, text)


def _raw_html_block_end_tag(line: str) -> str:
    match = re.match(r"^\s*<([A-Za-z][A-Za-z0-9:-]*)\b", line)
    if not match:
        return ""
    tag_name = match.group(1).lower()
    if tag_name not in {"iframe", "script", "style"}:
        return ""
    end_tag = f"</{tag_name}>"
    return "" if end_tag in line.lower() else end_tag


def _position_inside_markdown_link(line: str, position: int) -> bool:
    patterns = (
        r"\[!\[[^\]]*\]\([^)]+\)\]\([^)]+\)",
        r"!\[[^\]]*\]\([^)]+\)",
        r"\[[^\]]+\]\([^)]+\)",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, line):
            if match.start() <= position < match.end():
                return True
    return False


def _fenced_code_marker(line: str) -> str:
    match = re.match(r"^\s*(`{3,}|~{3,})", line)
    if not match:
        return ""
    return match.group(1)[0]


def _closes_fenced_code(line: str, marker: str) -> bool:
    return bool(marker and re.match(rf"^\s*{re.escape(marker)}{{3,}}\s*$", line))


def convert_urls_to_links(text: str) -> str:
    """Convert plain-text URLs to Markdown links robustly."""
    text = clean_duplicate_markdown_links(text)

    lines = text.split('\n')
    processed_lines = []
    raw_html_end_tag = ""
    fenced_code_marker = ""

    for line in lines:
        if fenced_code_marker:
            processed_lines.append(line)
            if _closes_fenced_code(line, fenced_code_marker):
                fenced_code_marker = ""
            continue

        marker = _fenced_code_marker(line)
        if marker:
            fenced_code_marker = marker
            processed_lines.append(line)
            continue

        if raw_html_end_tag:
            processed_lines.append(line)
            if raw_html_end_tag in line.lower():
                raw_html_end_tag = ""
            continue

        raw_html_end_tag = _raw_html_block_end_tag(line)
        if raw_html_end_tag:
            processed_lines.append(line)
            continue

        if 'http' in line:
            url_pattern = r'https?://[^\s\)\]>"\']+'
            matches = list(re.finditer(url_pattern, line))

            for match in reversed(matches):
                url = match.group()
                start_pos = match.start()

                prefix = line[:start_pos].lower()

                prefix_lines = prefix.split('\n')
                is_in_markdown_link = (
                    ('](' in prefix_lines[-1] if prefix_lines else False)
                    or _position_inside_markdown_link(line, start_pos)
                )

                prefix_words = prefix.split()
                last_word = prefix_words[-1] if prefix_words else ""
                is_in_html_attribute = any(attr in last_word for attr in [
                    'href=', 'src=', 'srcset=', 'poster=', 'data-src=', 'action=', 'cite='
                ])
                is_in_css_url = 'url(' in last_word

                if not (is_in_markdown_link or is_in_html_attribute or is_in_css_url):
                    line = line[:start_pos] + f'[{url}]({url})' + line[match.end():]

        processed_lines.append(line)

    return '\n'.join(processed_lines)


_BLOCK_LINK_CLOSE_RE = re.compile(r"^\]\((https?://[^)]+)\)(.*)$")
_X_STATUS_LINK_CLOSE_RE = re.compile(
    r"^(?P<body>.*)\]\((?P<url>https?://(?:www\.)?(?:x|twitter)\.com/[^)]+/status/[^)]+)\)(?P<trailing>.*)$",
    flags=re.IGNORECASE,
)
_X_IMAGE_LINK_RE = re.compile(
    r"^\[!\[[^\]]*\]\((?P<img>https?://[^)]+)\)\]\((?P<url>https?://(?:www\.)?(?:x|twitter)\.com/[^)]+/status/[^)]+)\)\s*$",
    flags=re.IGNORECASE,
)
_YOUTUBE_IMAGE_RE = re.compile(
    r"^!\[[^\]]*\]\((?P<url>https?://(?:www\.)?(?:youtube\.com/watch|youtu\.be/)[^)]+)\)\s*$",
    flags=re.IGNORECASE,
)
_TIKTOK_IFRAME_RE = re.compile(
    r"<iframe\b[^>]*(?:tiktok|iframe\.ly)[^>]*>\s*</iframe>",
    flags=re.IGNORECASE,
)
_THIRD_PARTY_COOKIE_IFRAME_RE = re.compile(
    r"<iframe\b[^>]*third-party-cookie-check-iframe[^>]*>\s*</iframe>",
    flags=re.IGNORECASE,
)
_TIKTOK_IMAGE_LINK_RE = re.compile(
    r"^\[!\[[^\]]*\]\((?P<img>https?://[^)]+)\)\]\((?P<url>https?://(?:www\.)?tiktok\.com/[^)]+)\)\s*$",
    flags=re.IGNORECASE,
)
_TIKTOK_AUTHOR_LINK_RE = re.compile(
    r"^\[(?P<label>@[^\]]+)\]\((?P<profile>https?://(?:www\.)?tiktok\.com/[^)]+)\)",
    flags=re.IGNORECASE,
)
_READ_MORE_LABELS = {"read full story", "read more", "continue reading"}


def _embedded_link_label(url: str) -> str:
    lower = url.lower()
    if "x.com/" in lower or "twitter.com/" in lower:
        return "View on X"
    if "tiktok.com/" in lower:
        return "View on TikTok"
    if "youtube.com/" in lower or "youtu.be/" in lower:
        return "View on YouTube"
    if "monosestocasticos.com/" in lower or "substack.com/" in lower:
        return "Read full story"
    return "View embedded item"


def _is_substack_profile_url(url: str) -> bool:
    return bool(re.search(r"https?://(?:www\.)?substack\.com/@", url, flags=re.IGNORECASE))


def _is_image_only_block(lines: list[str]) -> bool:
    content = [line.strip() for line in lines if line.strip()]
    return bool(content) and all(line.startswith("![") for line in content)


def _find_block_link_close(lines: list[str], open_idx: int) -> tuple[int, str, str] | None:
    depth = 1
    idx = open_idx + 1
    while idx < len(lines):
        stripped = lines[idx].strip()
        if stripped == "[":
            depth += 1
        else:
            close_match = _BLOCK_LINK_CLOSE_RE.match(stripped)
            if close_match:
                depth -= 1
                if depth == 0:
                    return idx, close_match.group(1), close_match.group(2).strip()
        idx += 1
    return None


def _is_multiline_x_embed_start(line: str) -> bool:
    stripped = line.lstrip()
    if not stripped.startswith("[!["):
        return False
    return not re.match(r"^\[!\[[^\]]*\]\([^)]+\)\]\(", stripped)


def _strip_multiline_embed_open(line: str) -> str:
    return re.sub(r"^(\s*)\[!", r"\1!", line, count=1)


def normalize_multiline_x_embeds(text: str) -> str:
    """Collapse old multiline Substack/X captures into compact local cards."""
    lines = text.splitlines()
    output: list[str] = []
    idx = 0

    while idx < len(lines):
        image_link_match = _X_IMAGE_LINK_RE.match(lines[idx].strip())
        if image_link_match:
            output.append('<div class="docflow-embed" markdown="1">')
            output.append(f"![]({image_link_match.group('img')})")
            output.append("")
            output.append(
                f"[{_embedded_link_label(image_link_match.group('url'))}]"
                f"({image_link_match.group('url')}){{ .docflow-embed-source }}"
            )
            output.append("</div>")
            idx += 1
            continue

        if not _is_multiline_x_embed_start(lines[idx]):
            output.append(lines[idx])
            idx += 1
            continue

        close_idx = -1
        close_match = None
        for scan_idx in range(idx + 1, len(lines)):
            match = _X_STATUS_LINK_CLOSE_RE.match(lines[scan_idx].strip())
            if match:
                close_idx = scan_idx
                close_match = match
                break
            if lines[scan_idx].startswith("# "):
                break

        if close_match is None:
            output.append(lines[idx])
            idx += 1
            continue

        url = close_match.group("url")
        final_body = close_match.group("body").rstrip()
        trailing = close_match.group("trailing").strip()
        content = lines[idx:close_idx]
        content[0] = _strip_multiline_embed_open(content[0])
        if final_body:
            content.append(final_body)

        output.append('<div class="docflow-embed" markdown="1">')
        output.extend(content)
        output.append("")
        output.append(f"[{_embedded_link_label(url)}]({url}){{ .docflow-embed-source }}")
        output.append("</div>")
        if trailing:
            lines.insert(close_idx + 1, trailing)
        idx = close_idx + 1

    result = "\n".join(output)
    if text.endswith("\n"):
        result += "\n"
    return result


def normalize_youtube_image_links(text: str) -> str:
    """Turn clipped YouTube image syntax into a normal video link card."""
    lines = text.splitlines()
    output: list[str] = []
    for line in lines:
        match = _YOUTUBE_IMAGE_RE.match(line.strip())
        if not match:
            output.append(line)
            continue
        url = match.group("url")
        output.append('<div class="docflow-embed" markdown="1">')
        output.append(f"[{_embedded_link_label(url)}]({url}){{ .docflow-embed-source }}")
        output.append("</div>")

    result = "\n".join(output)
    if text.endswith("\n"):
        result += "\n"
    return result


def _collapse_nested_block_links(lines: list[str], outer_url: str) -> list[str]:
    collapsed: list[str] = []
    idx = 0
    while idx < len(lines):
        if lines[idx].strip() != "[":
            collapsed.append(lines[idx])
            idx += 1
            continue

        close = _find_block_link_close(lines, idx)
        if close is None:
            collapsed.append(lines[idx])
            idx += 1
            continue

        close_idx, url, trailing = close
        body = lines[idx + 1 : close_idx]
        body_text = " ".join(line.strip() for line in body if line.strip())
        normalized_text = body_text.lower()
        if url == outer_url and normalized_text in _READ_MORE_LABELS:
            if trailing:
                collapsed.append(trailing)
            idx = close_idx + 1
            continue
        if body_text and not any(line.lstrip().startswith(("!", "#", "<")) for line in body):
            collapsed.append(f"[{body_text}]({url})")
            if trailing:
                collapsed.append(trailing)
            idx = close_idx + 1
            continue

        collapsed.extend(lines[idx : close_idx + 1])
        if trailing:
            collapsed.append(trailing)
        idx = close_idx + 1

    return collapsed


def normalize_markdown_block_links(text: str) -> str:
    """Convert Substack-style block links into parseable Markdown embed blocks."""
    lines = text.splitlines()
    output: list[str] = []
    idx = 0

    while idx < len(lines):
        if lines[idx].strip() != "[":
            output.append(lines[idx])
            idx += 1
            continue

        close = _find_block_link_close(lines, idx)
        if close is None:
            output.append(lines[idx])
            idx += 1
            continue

        close_idx, url, trailing = close
        content = lines[idx + 1 : close_idx]
        if not any(line.strip() for line in content):
            if trailing:
                lines.insert(close_idx + 1, trailing)
            idx = close_idx + 1
            continue

        if _is_substack_profile_url(url) and _is_image_only_block(content):
            if trailing:
                lines.insert(close_idx + 1, trailing)
            idx = close_idx + 1
            continue

        label = _embedded_link_label(url)
        output.append('<div class="docflow-embed" markdown="1">')
        output.extend(_collapse_nested_block_links(content, url))
        output.append("")
        output.append(f"[{label}]({url}){{ .docflow-embed-source }}")
        output.append("</div>")
        if trailing:
            lines.insert(close_idx + 1, trailing)
        idx = close_idx + 1

    result = "\n".join(output)
    if text.endswith("\n"):
        result += "\n"
    return result


def strip_unstable_embed_artifacts(text: str) -> str:
    """Remove third-party embed chrome that renders poorly in local archived pages."""
    text = _THIRD_PARTY_COOKIE_IFRAME_RE.sub("", text)
    text = _TIKTOK_IFRAME_RE.sub("", text)

    cleaned_lines: list[str] = []
    for line in text.splitlines():
        lowered = line.lower()
        if "tiktok failed to load" in lowered:
            continue
        if "3rd party cookies" in lowered:
            continue
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines)
    if text.endswith("\n"):
        result += "\n"
    return result


def normalize_tiktok_fallbacks(text: str) -> str:
    """Collapse TikTok fallback captures into compact local cards."""
    lines = text.splitlines()
    output: list[str] = []
    idx = 0

    while idx < len(lines):
        image_match = _TIKTOK_IMAGE_LINK_RE.match(lines[idx].strip())
        if not image_match:
            output.append(lines[idx])
            idx += 1
            continue

        image_line = lines[idx].strip()
        tiktok_url = image_match.group("url")
        next_idx = idx + 1
        while next_idx < len(lines) and not lines[next_idx].strip():
            next_idx += 1

        author_line = ""
        if next_idx < len(lines) and tiktok_url in lines[next_idx]:
            author_match = _TIKTOK_AUTHOR_LINK_RE.match(lines[next_idx].strip())
            if author_match:
                label = author_match.group("label")
                profile = author_match.group("profile")
                author_line = f"[{label}]({profile})"
            next_idx += 1

        output.append('<div class="docflow-embed docflow-embed-tiktok" markdown="1">')
        output.append(image_line)
        if author_line:
            output.append("")
            output.append(author_line)
        output.append("")
        output.append(f"[{_embedded_link_label(tiktok_url)}]({tiktok_url}){{ .docflow-embed-source }}")
        output.append("</div>")
        idx = next_idx

    result = "\n".join(output)
    if text.endswith("\n"):
        result += "\n"
    return result


_X_HANDLE_LINE_RE = re.compile(r"^@[A-Za-z0-9_]{1,20}$")
_X_HANDLE_LINE_END_RE = re.compile(r"@[A-Za-z0-9_]{1,20}$")
_X_HANDLE_CONTINUATION_RE = re.compile(r"^[,;:!?]\s*(?:and|or|y|e)$", re.IGNORECASE)
_X_HANDLE_INLINE_CONTINUATION_RE = re.compile(r"^(?:and|or|y|e)\s+@[A-Za-z0-9_]{1,20}\b", re.IGNORECASE)


def normalize_x_handle_linebreaks(content: str) -> str:
    """Keep standalone X handles inline with their following text."""
    lines = content.split("\n")
    if len(lines) < 2:
        return content

    output: list[str] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()
        is_standalone_handle = bool(_X_HANDLE_LINE_RE.fullmatch(stripped))
        if not is_standalone_handle:
            next_text = lines[idx + 1].strip() if idx + 1 < len(lines) else ""
            if not (
                _X_HANDLE_LINE_END_RE.search(stripped)
                and next_text
                and (
                    next_text[0] in ",.;:!?"
                    or next_text[0] == "·"
                    or _X_HANDLE_LINE_RE.fullmatch(next_text)
                    or _X_HANDLE_INLINE_CONTINUATION_RE.match(next_text)
                )
            ):
                output.append(line)
                idx += 1
                continue

        if not stripped:
            output.append(line)
            idx += 1
            continue

        combined = line.rstrip()
        idx += 1
        while idx < len(lines):
            next_line = lines[idx]
            next_text = next_line.strip()
            if not next_text:
                break
            if next_text.startswith("<"):
                break

            first_char = next_text[0]
            if first_char in ",.;:!?":
                combined += next_text
                idx += 1
                if _X_HANDLE_CONTINUATION_RE.fullmatch(next_text):
                    continue
                if len(next_text) > 1:
                    break
                continue
            if first_char == "·":
                combined += " " + next_text
                idx += 1
                if len(next_text) > 1:
                    break
                continue
            if _X_HANDLE_LINE_RE.fullmatch(next_text):
                combined += " " + next_text
                idx += 1
                continue
            if _X_HANDLE_INLINE_CONTINUATION_RE.match(next_text):
                combined += " " + next_text
                idx += 1
                break

            combined += " " + next_text
            idx += 1
            break

        output.append(combined)

    return "\n".join(output)


def convert_newlines_to_br(html_text: str) -> str:
    """
    Convert single line breaks to <br> elements, but only inside content,
    not between HTML block elements.
    """
    def replace_in_content(match):
        tag_open = match.group(1)
        content = match.group(2)
        tag_close = match.group(3)
        if "docflow-embed" in tag_open:
            return match.group(0)

        content = normalize_x_handle_linebreaks(content)
        content_with_br = content.replace('\n', '<br>\n')

        return f"{tag_open}{content_with_br}{tag_close}"

    html_text = re.sub(r'(<p\b[^>]*>)(.*?)(</p>)', replace_in_content, html_text, flags=re.DOTALL)
    return re.sub(r'(<div\b[^>]*>)(.*?)(</div>)', replace_in_content, html_text, flags=re.DOTALL)


def markdown_to_html(md_text: str, title: str = None) -> str:
    """
    Convert Markdown text to full HTML with cleanup and clickable URLs.
    """
    import markdown

    md_text = md_text.replace('\xa0', ' ')
    front_matter, md_body = split_front_matter(md_text)
    md_body = strip_unstable_embed_artifacts(md_body)
    md_body = normalize_tiktok_fallbacks(md_body)
    md_body = normalize_youtube_image_links(md_body)
    md_body = normalize_multiline_x_embeds(md_body)
    md_body = normalize_markdown_block_links(md_body)
    md_body = convert_urls_to_links(md_body)
    md_body = normalize_docflow_link_cards(md_body)

    try:
        html_body = markdown.markdown(
            md_body,
            extensions=[
                "fenced_code",
                "tables",
                "toc",
                "attr_list",
                "md_in_html",
                "def_list",
            ],
            output_format="html5",
        )
    except Exception as e:
        print(f"⚠️  Error converting markdown, trying without extensions: {e}")
        html_body = markdown.markdown(md_body, output_format="html5")

    html_body = convert_newlines_to_br(html_body)

    if title and front_matter.get("title", "").startswith(TWEET_TITLE_PREFIX):
        title = TWEET_TITLE_PREFIX + title.removeprefix(TWEET_TITLE_PREFIX)
    title_tag = f"<title>{title}</title>\n" if title else ""
    meta_tags = front_matter_meta_tags(front_matter)
    original_link = original_source_link_html(front_matter)
    source_x_post_link = source_x_post_link_html(front_matter)
    author_line = author_html(front_matter)
    return (
        "<!DOCTYPE html>\n"
        "<html>\n<head>\n<meta charset=\"UTF-8\">\n"
        f"{meta_tags}"
        f"{title_tag}"
        "<style>\n"
        ".docflow-author { color: #555; font-size: 0.95rem; margin: 0 0 1.5rem; }\n"
        ".docflow-original-link { overflow-wrap: anywhere; word-break: break-word; }\n"
        f"{_DOCFLOW_LINK_CARD_CSS}"
        "</style>\n"
        "</head>\n<body>\n"
        f"{author_line}"
        f"{original_link}"
        f"{source_x_post_link}"
        f"{html_body}\n"
        "</body>\n</html>\n"
    )


def extract_html_body(html: str) -> str:
    """Extract content inside the <body> tag."""
    body = re.search(r"<body>(.*)</body>", html, re.DOTALL | re.IGNORECASE)
    return body.group(1).strip() if body else html


def markdown_to_html_body(md_text: str, title: str = None) -> str:
    """Convert Markdown to HTML and return only the <body> content."""
    return extract_html_body(markdown_to_html(md_text, title))
