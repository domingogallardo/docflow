#!/usr/bin/env python3
"""Convert a public tweet into a self-contained Markdown file."""
from __future__ import annotations

import argparse
import html
import json
import re
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse, parse_qsl, urlencode, urljoin, urlunparse
from typing import List, Optional, Sequence, Tuple

try:  # pragma: no cover - optional import
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError, sync_playwright
except ImportError:  # pragma: no cover - environment without Playwright
    PlaywrightTimeoutError = RuntimeError  # type: ignore[misc,assignment]
    sync_playwright = None  # type: ignore[assignment]

import config as cfg
from utils.markdown_utils import enrich_markdown_metadata, front_matter_block, link_card_markdown

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
)
STEALTH_SNIPPET = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
window.chrome = window.chrome || { runtime: {} };
const originalQuery = window.navigator.permissions.query;
window.navigator.permissions.query = (parameters) => (
  parameters.name === 'notifications'
    ? Promise.resolve({ state: Notification.permission })
    : originalQuery(parameters)
);
"""


STAT_KEYWORDS = (
    "retweet",
    "retuits",
    "retuit",
    "repost",
    "republicaciones",
    "quotes",
    "citas",
    "likes",
    "me gusta",
    "favoritos",
    "bookmarks",
    "marcadores",
    "views",
    "visualizaciones",
    "impresiones",
    "replies",
    "respuestas",
    "shares",
    "compartidos",
    "guardados",
    "read repl",
    "leer resp",
)
STAT_NUMBER_RE = re.compile(r"^\d[\d.,]*(?:\s?[kmbKMB])?$")
TIME_RE = re.compile(r"\b\d{1,2}:\d{2}\b")
METRIC_TOKEN_RE = re.compile(r"[0-9]+(?:[.,][0-9]+)?[kmb]?|[a-záéíóúñü]+", re.IGNORECASE)
METRIC_NUMBER_TOKEN_RE = re.compile(r"^\d+(?:[.,]\d+)?[kmb]?$", re.IGNORECASE)
HANDLE_ONLY_RE = re.compile(r"^@[A-Za-z0-9_]+$")
INLINE_AUTHOR_HANDLE_ONLY_RE = re.compile(
    r"^(?P<name>(?![#>\[])[^@\n]{1,80}?)(?P<handle>@[A-Za-z0-9_]{1,20})$"
)
INLINE_AUTHOR_HANDLE_TIME_RE = re.compile(
    r"^(?P<name>(?![#>\[])[^@\n]{1,80}?)(?P<handle>@[A-Za-z0-9_]{1,20})"
    r"(?P<rest>·.*)$"
)
INLINE_AUTHOR_TIME_RE = re.compile(
    r"^(?P<time>·\s*(?:\d+\s?[smhd]|[A-Z][a-z]{2,8}\s+\d{1,2}(?:,\s*20\d{2})?))"
    r"(?P<body>\S.*)$"
)
LINK_CARD_SOURCE_RE = re.compile(
    r"(?<![\s\n])(?P<source>(?:From|De) [A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,})\b"
)
LINK_CARD_TITLE_BOUNDARY_RE = re.compile(
    r"(?<=[.!?…\)])"
    r"(?=(?:[A-ZÁÉÍÓÚÜÑ0-9]|GitHub -|Release |Releases )"
    r"[^\n]{1,180}\n(?:From|De) [A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}\b)"
)
LEADING_POSSESSIVE_RE = re.compile(r"^[\'’]")
SENTENCE_END_RE = re.compile(r"[.!?…:;](?:[\"')\]”’]+)?$")
QUOTE_MARKERS = {"quote"}
QUOTED_TWEET_HEADING = "#### Tweet citado"
INLINE_QUOTED_TWEET_RE = re.compile(
    r"Quote(?=[A-ZÁÉÍÓÚÜÑ][^@\n]{1,80}@[A-Za-z0-9_]{1,20}(?:·|\b))"
)
QUOTE_MARKERS_JS = ", ".join(f'"{m}"' for m in sorted(QUOTE_MARKERS))
SHOW_MORE_LABELS = (
    "Show more",
    "Mostrar más",
    "Mostrar mais",
    "Ver más",
    "Ver mais",
    "Read more",
    "Leer más",
)
SHOW_MORE_LABELS_NORMALIZED = {
    "show more",
    "mostrar más",
    "mostrar mas",
    "mostrar mais",
    "ver más",
    "ver mas",
    "ver mais",
    "read more",
    "leer más",
    "leer mas",
}
TRANSLATION_PROMPT_LABELS_NORMALIZED = {
    "show translation",
    "see translation",
    "mostrar traducción",
    "mostrar traduccion",
    "ver traducción",
    "ver traduccion",
}
ARTICLE_PROMPT_LABELS_NORMALIZED = {
    "want to publish your own article",
    "upgrade to premium",
    "upgrade to premium+",
}
SUBSCRIBE_PROMPT_LABELS_NORMALIZED = {
    "subscribe",
    "click to subscribe",
}
PLATFORM_UI_PROMPT_LABELS_NORMALIZED = {
    "alt",
    "last edited",
    "opens edit history",
    "view activity",
}
TRANSLATION_PROMPT_INLINE_RE = re.compile(
    "|".join(
        re.escape(label)
        for label in sorted(TRANSLATION_PROMPT_LABELS_NORMALIZED, key=len, reverse=True)
    ),
    re.IGNORECASE,
)
ARTICLE_PROMPT_INLINE_RE = re.compile(
    r"Want\s+to\s+publish\s+your\s+own\s+Article\?\s*Upgrade\s+to\s+Premium\+?",
    re.IGNORECASE,
)
SUBSCRIBE_PROMPT_WITH_HANDLE_RE = re.compile(
    r"@(?P<handle>[A-Za-z0-9_]{1,20})"
    r"Subscribe\s*Click\s*to\s*Subscribe\s*to\s*(?P=handle)",
    re.IGNORECASE,
)
SUBSCRIBE_PROMPT_LINE_RE = re.compile(
    r"^Subscribe\s*Click\s*to\s*Subscribe\s*to\s*@?[A-Za-z0-9_]{1,20}$",
    re.IGNORECASE,
)
PLATFORM_UI_PROMPT_INLINE_RE = re.compile(
    r"(Last edited|Opens edit history|View activity)",
    re.IGNORECASE,
)
COMPACT_ARTICLE_METRIC_PREAMBLE_RE = re.compile(
    # Individual counters have no separator, so count their digits after matching.
    # Repeating overlapping digit groups here causes catastrophic backtracking.
    r"^(?P<prefix>.+?)(?P<metrics>\d[\d.,kmbKMB]*[kmbKMB])"
    r"(?P<body>[A-ZÁÉÍÓÚÜÑ][^\n]*)$"
)
EMBEDDED_TWEET_DATE_RE = re.compile(
    r"^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|"
    r"Ene|Feb|Mar|Abr|May|Jun|Jul|Ago|Sep|Oct|Nov|Dic)\s+\d{1,2}$",
    re.IGNORECASE,
)
COMPACT_TIMESTAMP_TAIL_RE = re.compile(
    r"\d{1,2}:\d{2}\s*(?:AM|PM)\s*·\s*"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+"
    r"\d{1,2},\s+20\d{2}(?P<tail>.*)$",
    re.IGNORECASE,
)
COMPACT_METRIC_TAIL_HINTS = (
    "view",
    "views",
    "visualizaciones",
    "impresiones",
    "relevant",
    "relevante",
    "quote",
    "quotes",
    "reply",
    "replies",
    "retweet",
    "retweets",
    "repost",
    "likes",
    "bookmarks",
    "access your post analytics",
    "unlock advanced analytics",
    "unlock advanced anlytics",
    "learn more",
)
POLL_METADATA_RE = re.compile(
    r"(?P<count>\d[\d,.]*)\s+(?P<label>votes|votos)\s*·\s*"
    r"(?P<remaining>\d+\s+[^·\n]*?(?:left|restantes?))",
    re.IGNORECASE,
)
POLL_OPTION_RESULT_RE = re.compile(
    r"(?P<label>.+?)(?P<percent>\d{1,3}(?:[.,]\d+)?%)"
)
TWIMG_EMOJI_PATH_RE = re.compile(r"/emoji/v\d+/(?:svg|72x72)/([0-9a-fA-F-]+)\.[a-z0-9]+$")
VALID_CAPTURE_SOURCES = {"liked", "posted"}
VALID_POSTED_KINDS = {"post", "repost", "reply"}
PLATFORM_PROMO_STRONG_PHRASES = (
    "access your post analytics",
    "unlock advanced analytics with premium",
    "unlock advanced analytics with x premium",
    "unlock advanced anlytics with premium",
    "unlock advanced anlytics with x premium",
)
PLATFORM_PROMO_WEAK_PHRASES = {"learn more"}
PLATFORM_PROMO_ALL_PHRASES = (
    *PLATFORM_PROMO_STRONG_PHRASES,
    *sorted(PLATFORM_PROMO_WEAK_PHRASES),
)
METRIC_TAIL_MARKERS = {
    "relevant",
    "relevante",
    "view quote",
    "view quotes",
    "view reply",
    "view replies",
    "view post engagements",
    "there's a new version of this post",
    "there’s a new version of this post",
    "see the latest post",
}
REPLY_CONTROL_PROMPTS = {
    "who can reply",
    "you can reply to this post",
    "you can reply to this reply",
}
METRIC_WORD_TOKENS = {
    "am",
    "pm",
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
    "ene",
    "abr",
    "ago",
    "dic",
    "retweet",
    "retweets",
    "retuit",
    "retuits",
    "repost",
    "reposts",
    "republicaciones",
    "quote",
    "quotes",
    "citas",
    "likes",
    "me",
    "gusta",
    "favoritos",
    "bookmarks",
    "marcadores",
    "views",
    "view",
    "visualizaciones",
    "impresiones",
    "replies",
    "reply",
    "respuestas",
    "shares",
    "compartidos",
    "guardados",
    "read",
    "repl",
    "leer",
    "resp",
    "relevant",
    "relevante",
}
THREAD_MAX_MINUTES = 24 * 60
THREAD_MARKER_RE = re.compile(r"\bthread\b|\bhilo\b", re.IGNORECASE)
WAIT_MS = 1000
TWEET_DETAIL_WAIT_MS = 5000
MAX_CONVERSATION_PARENTS = 20
SHOW_MORE_WAIT_MS = 600
LOGIN_URL_HINTS = ("/login", "/i/flow/login", "/i/flow/signup", "/account/access")
LOGIN_SELECTORS = (
    "input[name='text']",
    "input[type='password']",
    "[data-testid='loginButton']",
    "[data-testid='LoginForm_Login_Button']",
)
LOGIN_TEXT_HINTS = (
    "Sign in to X",
    "Inicia sesion",
    "Inicia sesión",
    "Iniciar sesion",
    "Iniciar sesión",
)
ARTICLE_TEXT_WITH_EMOJI_SCRIPT = """el => {
  const root = el.closest('article, div[data-testid="tweet"]') || el;
  const clone = root.cloneNode(true);
  const decodeEmoji = (url) => {
    try {
      const pathname = new URL(url, window.location.href).pathname;
      const match = pathname.match(/\\/emoji\\/v\\d+\\/(?:svg|72x72)\\/([0-9a-fA-F-]+)\\.[a-z0-9]+$/);
      if (!match) return null;
      const codepoints = match[1]
        .split('-')
        .map((part) => Number.parseInt(part, 16));
      if (!codepoints.length || codepoints.some((value) => Number.isNaN(value))) {
        return null;
      }
      return String.fromCodePoint(...codepoints);
    } catch (error) {
      return null;
    }
  };

  clone.querySelectorAll('img').forEach((img) => {
    const src = img.getAttribute('src') || '';
    const emoji = decodeEmoji(src);
    if (!emoji) {
      return;
    }
    img.replaceWith(document.createTextNode(emoji));
  });

  return clone.innerText;
}"""
UNAVAILABLE_TEXT_HINTS = (
    "This Post is unavailable",
    "This post is unavailable",
    "You're unable to view this Post",
    "You are unable to view this Post",
    "This Post is from a suspended account",
    "This Post is from an account you blocked",
    "This post was deleted",
    "Esta publicacion no esta disponible",
    "Esta publicación no está disponible",
    "Este post no esta disponible",
    "Este post no está disponible",
    "No se puede ver este post",
    "No puedes ver este post",
)


@dataclass(frozen=True)
class LinkCard:
    domain: str | None = None
    title: str | None = None
    description: str | None = None
    image_url: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class TweetParts:
    author_name: str | None
    author_handle: str | None
    body_text: str
    avatar_url: str | None
    trailing_media_lines: List[str]
    media_present: bool
    external_link: str | None
    link_card: LinkCard | None = None
    is_article: bool = False


@dataclass(frozen=True)
class ReplyParentContext:
    url: str
    parts: TweetParts | None = None


def rebuild_urls_from_lines(text: str) -> str:
    """Rebuild URLs that X splits with line breaks and ellipses."""
    lines = text.splitlines()
    out: List[str] = []
    building_url = False

    for original_line in lines:
        stripped = original_line.strip()

        if stripped.startswith(("https://", "http://")):
            if "…" in stripped:
                before, _, after = stripped.partition("…")
                if before:
                    out.append(before)
                building_url = False
                remainder = after.lstrip()
                if remainder:
                    out.append(remainder)
            else:
                out.append(stripped)
                building_url = True
            continue

        if building_url:
            if not stripped or stripped.endswith(":"):
                out.append(original_line)
                building_url = False
                continue
            if "…" in stripped:
                before, _, after = stripped.partition("…")
                if before:
                    out[-1] = out[-1] + before
                building_url = False
                remainder = after.lstrip()
                if remainder:
                    out.append(remainder)
                continue
            out[-1] = out[-1] + stripped
        else:
            if stripped == "…":
                continue
            if stripped.startswith("…"):
                remainder = stripped.lstrip("…").lstrip()
                if remainder:
                    out.append(remainder)
                continue
            out.append(original_line)

    return "\n".join(out)


def normalize_inline_mention_breaks(text: str) -> str:
    """Collapse line breaks introduced around inline @mentions and possessives."""
    lines = text.splitlines()
    normalized: List[str] = []

    for idx, original_line in enumerate(lines):
        stripped = original_line.strip()
        next_line = lines[idx + 1].strip() if idx + 1 < len(lines) else ""
        if not stripped:
            normalized.append("")
            continue
        if (
            normalized
            and HANDLE_ONLY_RE.match(normalized[-1])
            and LEADING_POSSESSIVE_RE.match(stripped)
        ):
            normalized[-1] = normalized[-1] + stripped
            continue
        if normalized and LEADING_POSSESSIVE_RE.match(stripped):
            normalized[-1] = normalized[-1] + stripped
            continue
        if (
            normalized
            and HANDLE_ONLY_RE.match(stripped)
            and next_line
            and LEADING_POSSESSIVE_RE.match(next_line)
            and normalized[-1]
            and not SENTENCE_END_RE.search(normalized[-1].rstrip())
        ):
            normalized[-1] = normalized[-1].rstrip() + " " + stripped
            continue
        normalized.append(stripped)

    return "\n".join(normalized)


def _split_known_author_handle_line(
    line: str,
    *,
    author_name: str | None,
    author_handle: str | None,
) -> List[str] | None:
    if not author_handle:
        return None
    handle = author_handle.strip().strip('"')
    if not handle:
        return None
    if not handle.startswith("@"):
        handle = f"@{handle}"

    expected_name = (author_name or "").strip().strip('"')
    if expected_name:
        compact_prefix = f"{expected_name}{handle}"
        spaced_prefix = f"{expected_name} {handle}"
        if line.startswith(compact_prefix):
            name = expected_name
            rest = line[len(compact_prefix) :].lstrip()
        elif line.startswith(spaced_prefix):
            name = expected_name
            rest = line[len(spaced_prefix) :].lstrip()
        else:
            idx = line.find(handle)
            if idx <= 0:
                return None
            name = line[:idx].rstrip()
            if not name.startswith(expected_name):
                return None
            display_suffix = name[len(expected_name) :].strip()
            if (
                len(display_suffix) > 24
                or re.search(r"[\w@/#]", display_suffix, flags=re.UNICODE)
            ):
                return None
            rest = line[idx + len(handle) :].lstrip()
    else:
        idx = line.find(handle)
        if idx <= 0:
            return None
        name = line[:idx].rstrip()
        rest = line[idx + len(handle) :].lstrip()

    if not name or name.startswith(("#", ">", "[")):
        return None
    author = f"{name} {handle}"
    if not rest:
        return [author]
    if rest.startswith((".", ":", "/")):
        return None

    time_match = INLINE_AUTHOR_TIME_RE.match(rest)
    if time_match:
        return [f"{author}{time_match.group('time').rstrip()}", time_match.group("body").lstrip()]
    return [author, rest]


def normalize_glued_author_body_breaks(
    text: str,
    *,
    author_name: str | None = None,
    author_handle: str | None = None,
) -> str:
    """Separate X's glued top author/handle label from the tweet body."""
    normalized: List[str] = []
    for original_line in text.splitlines():
        stripped = original_line.strip()
        if not stripped:
            normalized.append("")
            continue

        known_split = _split_known_author_handle_line(
            stripped,
            author_name=author_name,
            author_handle=author_handle,
        )
        if known_split is not None:
            normalized.extend(known_split)
            continue

        match = INLINE_AUTHOR_HANDLE_ONLY_RE.match(stripped) or INLINE_AUTHOR_HANDLE_TIME_RE.match(stripped)
        if not match:
            normalized.append(stripped)
            continue

        author = f"{match.group('name').rstrip()} {match.group('handle')}"
        rest = (match.groupdict().get("rest") or "").lstrip()
        if not rest:
            normalized.append(author)
            continue
        # Avoid turning email addresses or URL-like text into fake author lines.
        if rest.startswith((".", ":", "/")):
            normalized.append(stripped)
            continue

        time_match = INLINE_AUTHOR_TIME_RE.match(rest)
        if time_match:
            normalized.append(f"{author}{time_match.group('time').rstrip()}")
            normalized.append(time_match.group("body").lstrip())
            continue

        normalized.append(author)
        normalized.append(rest)

    return "\n".join(normalized)


def normalize_glued_link_card_breaks(text: str) -> str:
    """Separate compact X link-card title/source text from the tweet body."""
    text = LINK_CARD_SOURCE_RE.sub(r"\n\g<source>", text)
    return LINK_CARD_TITLE_BOUNDARY_RE.sub("\n", text)


def _domain_variants(url_or_domain: str | None) -> set[str]:
    if not url_or_domain:
        return set()
    value = url_or_domain.strip()
    if not value:
        return set()
    parsed = urlparse(value if "://" in value else f"https://{value}")
    host = (parsed.netloc or parsed.path).split("@")[-1].split(":")[0].lower()
    if not host:
        return set()
    variants = {host}
    if host.startswith("www."):
        variants.add(host[4:])
    else:
        variants.add(f"www.{host}")
    return variants


def _line_domain(line: str) -> str | None:
    stripped = line.strip()
    if not stripped:
        return None
    match = re.match(r"^(?:From|De)\s+([A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,})$", stripped)
    if match:
        return match.group(1).lower()
    if re.match(r"^[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}$", stripped):
        return stripped.lower()
    return None


def _is_probable_card_stop_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    return (
        _is_timestamp_line(stripped)
        or _is_metric_only_line(stripped)
        or _is_keyword_stat(stripped)
        or _is_show_more_line(stripped)
        or stripped.startswith("Original link:")
        or stripped.lower() in QUOTE_MARKERS
    )


def _strip_link_card_from_body(
    text: str,
    external_link: str | None,
    *,
    link_card: LinkCard | None = None,
) -> tuple[str, LinkCard | None]:
    """Remove X link-card preview text from tweet body and return captured card data."""
    domain_candidates = _domain_variants(external_link)
    if link_card:
        domain_candidates.update(_domain_variants(link_card.domain))
        domain_candidates.update(_domain_variants(link_card.url))
    shortener_domains = {"t.co", "www.t.co"}

    lines = text.splitlines()
    for idx, line in enumerate(lines):
        domain = _line_domain(line)
        if not domain:
            continue
        domain_matches = domain in domain_candidates
        can_use_preview_domain = not domain_candidates or domain_candidates <= shortener_domains
        if not domain_matches and not can_use_preview_domain:
            continue

        if idx == 0:
            start = idx
            title = None
        elif line.strip().lower().startswith(("from ", "de ")):
            start = idx - 1
            while start > 0 and not lines[start].strip():
                start -= 1
            title = lines[start].strip() or None
        else:
            start = idx
            title = None

        if start <= 0 and not any(candidate.strip() for candidate in lines[:start]):
            continue

        end = idx + 1
        while end < len(lines):
            candidate = lines[end].strip()
            if _is_probable_card_stop_line(candidate):
                break
            end += 1

        if title is None:
            title_idx = idx + 1
            while title_idx < end and not lines[title_idx].strip():
                title_idx += 1
            title = lines[title_idx].strip() if title_idx < end else None
            description_lines = [
                candidate.strip()
                for candidate in lines[title_idx + 1 : end]
                if candidate.strip()
            ]
        else:
            description_lines = [
                candidate.strip()
                for candidate in lines[idx + 1 : end]
                if candidate.strip()
            ]

        kept = lines[:start] + lines[end:]
        cleaned = "\n".join(_collapse_blank_lines([candidate.strip() for candidate in kept])).strip()
        card = LinkCard(
            domain=domain,
            title=title,
            description=" ".join(description_lines).strip() or None,
            url=external_link,
        )
        return cleaned, card

    return text.strip(), None


def strip_platform_inline_prompts(
    text: str,
    *,
    author_name: str | None = None,
    author_handle: str | None = None,
) -> str:
    """Remove standalone platform UI prompts embedded in tweet text."""
    def is_prompt_line(line: str) -> bool:
        probe = re.sub(r"(?i)<br\s*/?>", "", line).strip()
        probe = re.sub(r"(?i)^<p>\s*", "", probe)
        probe = re.sub(r"(?i)\s*</p>$", "", probe)
        normalized = _normalize_platform_text(probe)
        return (
            normalized in TRANSLATION_PROMPT_LABELS_NORMALIZED
            or normalized in ARTICLE_PROMPT_LABELS_NORMALIZED
            or normalized in SUBSCRIBE_PROMPT_LABELS_NORMALIZED
            or normalized in PLATFORM_UI_PROMPT_LABELS_NORMALIZED
            or bool(SUBSCRIBE_PROMPT_LINE_RE.match(probe))
        )

    def strip_subscribe_prompt(line: str) -> str:
        return SUBSCRIBE_PROMPT_WITH_HANDLE_RE.sub(
            lambda match: f"@{match.group('handle')}\n",
            line,
        )

    def strip_glued_prompt(line: str) -> str:
        def repl(match: re.Match[str]) -> str:
            start, end = match.span()
            previous = line[start - 1] if start > 0 else ""
            following = line[end] if end < len(line) else ""
            previous_dense = bool(previous and not previous.isspace() and previous not in '<>/"\'([{')
            following_dense = bool(following and not following.isspace() and following not in '<>/"\')]},.;:!?')
            if previous_dense and following_dense:
                return "\n"
            if previous_dense or following_dense:
                return " "
            return match.group(0)

        return TRANSLATION_PROMPT_INLINE_RE.sub(repl, line)

    def strip_article_prompt_tail(line: str) -> str:
        match = ARTICLE_PROMPT_INLINE_RE.search(line)
        if not match:
            return line
        before = line[: match.start()].rstrip()
        after = line[match.end() :].lstrip()
        if before and after:
            return f"{before}\n{after}"
        return before or after

    def strip_platform_ui_prompts(line: str) -> str:
        parts: List[str] = []
        cursor = 0
        for match in PLATFORM_UI_PROMPT_INLINE_RE.finditer(line):
            before = line[cursor : match.start()].strip()
            if before:
                parts.append(before)
            cursor = match.end()
        after = line[cursor:].strip()
        if after:
            parts.append(after)
        return "\n".join(parts)

    filtered: List[str] = []
    for line in text.splitlines():
        if not line.strip():
            filtered.append("")
            continue
        if is_prompt_line(line):
            continue
        cleaned = normalize_glued_link_card_breaks(
            strip_platform_ui_prompts(
                strip_glued_prompt(strip_subscribe_prompt(strip_article_prompt_tail(line)))
            )
        )
        for cleaned_line in cleaned.splitlines():
            if is_prompt_line(cleaned_line):
                continue
            filtered.extend(
                normalized_line.strip()
                for normalized_line in normalize_glued_author_body_breaks(
                    cleaned_line,
                    author_name=author_name,
                    author_handle=author_handle,
                ).splitlines()
            )
    return "\n".join(_collapse_blank_lines(filtered))


def strip_article_metric_preamble(
    text: str,
    *,
    author_handle: str | None = None,
) -> str:
    """Remove X Article metric counters around article and embedded-tweet text."""
    lines = text.splitlines()
    if len(lines) < 3:
        return text

    handle = (author_handle or "").strip().strip('"')
    if handle and not handle.startswith("@"):
        handle = f"@{handle}"
    search_limit = min(len(lines), 10)
    cleaned_text: str | None = None

    if len(lines) >= 6:
        for idx in range(2, search_limit):
            stripped = lines[idx].strip()
            if not _is_numeric_stat(stripped):
                continue

            before = [line.strip() for line in lines[:idx] if line.strip()]
            if len(before) < 2:
                continue
            if before[-1].endswith(":"):
                continue
            if handle:
                has_author_handle = any(line == handle or handle in line for line in before[:3])
            else:
                has_author_handle = any(HANDLE_ONLY_RE.match(line) for line in before[:3])
            if not has_author_handle:
                continue

            end = idx
            while end < len(lines) and _is_numeric_stat(lines[end].strip()):
                end += 1
            if end - idx < 4:
                continue

            next_text = ""
            for candidate in lines[end:]:
                next_text = candidate.strip()
                if next_text:
                    break
            if not next_text or _is_metric_only_line(next_text):
                continue

            cleaned_text = "\n".join([*lines[:idx], *lines[end:]])
            break

    if cleaned_text is None:
        compact = _strip_compact_article_metric_preamble(lines, handle=handle)
        cleaned_text = compact if compact is not None else text

    embedded = _strip_embedded_article_metric_blocks(cleaned_text.splitlines())
    return embedded if embedded is not None else cleaned_text


def _strip_compact_article_metric_preamble(lines: List[str], *, handle: str) -> str | None:
    search_limit = min(len(lines), 10)
    for idx in range(2, search_limit):
        stripped = lines[idx].strip()
        match = COMPACT_ARTICLE_METRIC_PREAMBLE_RE.match(stripped)
        if not match:
            continue

        before = [line.strip() for line in lines[:idx] if line.strip()]
        if len(before) < 2:
            continue
        if handle:
            has_author_handle = any(line == handle or handle in line for line in before[:3])
        else:
            has_author_handle = any(HANDLE_ONLY_RE.match(line) for line in before[:3])
        if not has_author_handle:
            continue

        metrics = match.group("metrics")
        compact_metrics = re.sub(r"[.,\s]", "", metrics).lower()
        if not re.search(r"\d[kmb]$", compact_metrics) or len(re.findall(r"\d", compact_metrics)) < 4:
            continue

        prefix = match.group("prefix").rstrip()
        body = match.group("body").lstrip()
        if not prefix or not body or _is_metric_only_line(body):
            continue

        return "\n".join([*lines[:idx], prefix, body, *lines[idx + 1 :]])
    return None


def _strip_embedded_article_metric_blocks(lines: List[str]) -> str | None:
    cleaned: List[str] = []
    idx = 0
    changed = False
    while idx < len(lines):
        stripped = lines[idx].strip()
        if not _is_numeric_stat(stripped):
            cleaned.append(lines[idx])
            idx += 1
            continue

        end = idx
        while end < len(lines) and _is_numeric_stat(lines[end].strip()):
            end += 1
        if end - idx >= 4 and _has_embedded_tweet_chrome(lines, idx):
            next_text = next((line.strip() for line in lines[end:] if line.strip()), "")
            if next_text and not _is_metric_only_line(next_text):
                changed = True
                idx = end
                continue

        cleaned.extend(lines[idx:end])
        idx = end

    return "\n".join(cleaned) if changed else None


def _has_embedded_tweet_chrome(lines: List[str], metric_idx: int) -> bool:
    previous = [line.strip() for line in lines[max(0, metric_idx - 12) : metric_idx] if line.strip()]
    if not any(HANDLE_ONLY_RE.match(line) for line in previous):
        return False
    return any(line == "·" or EMBEDDED_TWEET_DATE_RE.match(line) for line in previous)


def _safe_filename(name: str) -> str:
    cleaned = "".join(ch for ch in name if ch not in '<>:"/\\|?*#').strip()
    cleaned = " ".join(cleaned.split())
    return cleaned[:200] or "Tweet"


def _build_title(author_name: str | None, author_handle: str | None, *, kind: str = "Tweet") -> str:
    base = kind
    if author_name or author_handle:
        base += " by "
        if author_name:
            base += author_name
        if author_handle:
            base += f" ({author_handle})"
    return base


def _normalize_capture_source(capture_source: str | None) -> str:
    normalized = (capture_source or "liked").strip().lower()
    if normalized not in VALID_CAPTURE_SOURCES:
        raise ValueError(
            f"Unsupported capture_source '{capture_source}'. "
            f"Use one of: {', '.join(sorted(VALID_CAPTURE_SOURCES))}."
        )
    return normalized


def _normalize_posted_kind(posted_kind: str | None) -> str | None:
    if not posted_kind:
        return None
    normalized = posted_kind.strip().lower()
    if normalized not in VALID_POSTED_KINDS:
        raise ValueError(
            f"Unsupported posted_kind '{posted_kind}'. "
            f"Use one of: {', '.join(sorted(VALID_POSTED_KINDS))}."
        )
    return normalized


def _build_filename(url: str, author_handle: str | None, *, capture_source: str = "liked") -> str:
    tweet_id = Path(urlparse(url).path).name or "tweet"
    handle = (author_handle or "tweet").lstrip("@") or "tweet"
    source = _normalize_capture_source(capture_source)
    prefix = "Tweet posted" if source == "posted" else "Tweet"
    base = f"{prefix} - {handle}-{tweet_id}"
    return f"{_safe_filename(base)}.md"


def _format_wait_ms(wait_ms: int) -> str:
    seconds = wait_ms / 1000
    label = f"{seconds:.1f}".rstrip("0").rstrip(".")
    return f"{label}s"


def _wait_with_log(page, wait_ms: int, reason: str) -> None:
    if wait_ms <= 0:
        return
    print(f"⏳ Waiting {_format_wait_ms(wait_ms)} to {reason}...")
    page.wait_for_timeout(wait_ms)


def _wait_for_tweet_detail(page, timeout_ms: int) -> object | None:
    if timeout_ms <= 0:
        return None
    try:
        with page.expect_response(
            lambda resp: "TweetDetail" in resp.url,
            timeout=timeout_ms,
        ) as response_info:
            pass
    except PlaywrightTimeoutError:
        return None
    try:
        return response_info.value.json()
    except Exception:
        return None


def _has_any_selector(page, selectors: tuple[str, ...]) -> bool:
    for selector in selectors:
        try:
            if page.locator(selector).count() > 0:
                return True
        except Exception:
            continue
    return False


def _has_any_text(page, texts: tuple[str, ...]) -> bool:
    for text in texts:
        try:
            if page.locator(f"text={text}").count() > 0:
                return True
        except Exception:
            continue
    return False


def _detect_access_issue(page) -> str | None:
    if page is None:
        return None
    try:
        current_url = page.url or ""
    except Exception:
        current_url = ""
    if current_url and any(fragment in current_url for fragment in LOGIN_URL_HINTS):
        return "X requires login (login wall)."
    if _has_any_selector(page, LOGIN_SELECTORS) or _has_any_text(page, LOGIN_TEXT_HINTS):
        return "X requires login (login wall)."
    if _has_any_text(page, UNAVAILABLE_TEXT_HINTS):
        return "Tweet unavailable (deleted, protected, or restricted)."
    return None


def _raise_if_access_issue(page) -> None:
    if _has_any_selector(page, ("iframe[src*='captcha']",)):
        raise XAuthenticationError("X presented a CAPTCHA.")
    issue = _detect_access_issue(page)
    if issue and "login wall" in issue:
        raise XAuthenticationError(issue)
    if issue:
        raise RuntimeError(issue)


class XAuthenticationError(RuntimeError):
    """X rejected the session or requires interactive authentication."""


def _navigate_to_tweet(page, url: str):
    response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if response is not None and response.status in (401, 403):
        raise XAuthenticationError(f"X rejected access (HTTP {response.status}).")
    if response is not None and response.status >= 400:
        raise RuntimeError(f"X returned HTTP {response.status} for the tweet.")
    _raise_if_access_issue(page)
    return response


def _expand_show_more(article, page, *, wait_ms: int = SHOW_MORE_WAIT_MS) -> None:
    """Click inline "Show more" buttons to expand truncated tweet text."""
    if article is None or page is None:
        return
    for label in SHOW_MORE_LABELS:
        try:
            buttons = article.get_by_role("button", name=label, exact=True)
        except Exception:
            continue
        try:
            count = buttons.count()
        except Exception:
            continue
        for idx in range(count):
            try:
                buttons.nth(idx).click(timeout=2000)
                if wait_ms > 0:
                    page.wait_for_timeout(wait_ms)
            except Exception:
                continue


def _read_article_text(
    article,
    tweet_url: str,
    *,
    page=None,
    anchor_handle=None,
    timeout_ms: int = 15000,
) -> str:
    tweet_id = _status_id_from_url(tweet_url)
    current = article
    last_exc: PlaywrightTimeoutError | None = None

    for _ in range(3):
        best_text: str | None = None
        if page is not None and tweet_id:
            evaluated = _evaluate_article_text(page, tweet_id)
            best_text = _prefer_richer_text(best_text, evaluated)
        if anchor_handle is not None:
            try:
                text = anchor_handle.evaluate(ARTICLE_TEXT_WITH_EMOJI_SCRIPT)
                best_text = _prefer_richer_text(best_text, text)
            except Exception:
                pass
        if best_text and "\n" not in best_text:
            try:
                refined = current.evaluate(ARTICLE_TEXT_WITH_EMOJI_SCRIPT)
                best_text = _prefer_richer_text(best_text, refined)
            except Exception:
                pass
        try:
            text = current.inner_text(timeout=timeout_ms)
            best_text = _prefer_richer_text(best_text, text)
        except PlaywrightTimeoutError as exc:
            last_exc = exc
            try:
                content = current.text_content(timeout=5000)
            except PlaywrightTimeoutError:
                content = None
            if content:
                best_text = _prefer_richer_text(best_text, content)
        if best_text:
            return best_text
        if page is None:
            break
        _wait_with_log(page, WAIT_MS, "retry tweet text")
        refreshed = _locate_tweet_article(page, tweet_url, timeout_ms=timeout_ms)
        if refreshed is None:
            break
        _expand_show_more(refreshed, page)
        current = refreshed

    if current is not None:
        try:
            return current.evaluate(ARTICLE_TEXT_WITH_EMOJI_SCRIPT)
        except Exception:
            pass
    if last_exc:
        raise last_exc
    raise RuntimeError("Could not read tweet text.")


def _anchor_handle_for_tweet(page, tweet_url: str):
    if page is None:
        return None
    tweet_id = _status_id_from_url(tweet_url)
    if not tweet_id:
        return None
    selector = f"a[href*='/status/{tweet_id}']"
    try:
        return page.locator(selector).first.element_handle()
    except Exception:
        return None


def _evaluate_article_text(page, tweet_id: str) -> str | None:
    if page is None or not tweet_id:
        return None
    try:
        selector = f"a[href*='/status/{tweet_id}']"
        return page.locator(selector).first.evaluate(ARTICLE_TEXT_WITH_EMOJI_SCRIPT)
    except Exception:
        return None


def _status_id_datetime(url: str) -> datetime | None:
    """Decode a post's Snowflake timestamp when the page omits its date."""
    status_id = urlparse(url).path.rsplit("/", 1)[-1]
    if not status_id.isascii() or not status_id.isdecimal() or len(status_id) > 19:
        return None
    snowflake = int(status_id)
    if not (1 << 22 <= snowflake < 1 << 63):
        return None
    epoch = datetime(2010, 11, 4, 1, 42, 54, 657000, tzinfo=timezone.utc)
    return epoch + timedelta(milliseconds=snowflake >> 22)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _minutes_since(entry_time: str | None, anchor_time: str | None) -> float | None:
    entry_dt = _parse_iso_datetime(entry_time)
    anchor_dt = _parse_iso_datetime(anchor_time)
    if not entry_dt or not anchor_dt:
        return None
    return (anchor_dt - entry_dt).total_seconds() / 60


def _parse_twitter_created_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.strptime(value, "%a %b %d %H:%M:%S %z %Y")
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def _minutes_between(entry_time: datetime | None, anchor_time: datetime | None) -> float | None:
    if not entry_time or not anchor_time:
        return None
    return (anchor_time - entry_time).total_seconds() / 60


def _extract_author_details(article) -> tuple[str | None, str | None]:
    author_name = None
    author_handle = None
    for txt in article.locator("span").all_text_contents():
        text = txt.strip()
        if not text:
            continue
        if text.startswith("@") and author_handle is None:
            author_handle = text
            continue
        if author_name is None and not text.startswith("@"):
            author_name = text
    return author_name, author_handle


def _extract_time_details(
    article, tweet_url: str | None = None,
) -> tuple[str | None, str | None]:
    tweet_id = _status_id_from_url(tweet_url)
    selector = f"a[href$='/status/{tweet_id}'] time" if tweet_id else "time"
    time_el = article.locator(selector).first
    time_text = time_datetime = None
    if time_el.count():
        with suppress(Exception):
            time_text = time_el.inner_text().strip() or None
        time_datetime = time_el.get_attribute("datetime")
    if not time_datetime and tweet_url:
        timestamp = _status_id_datetime(tweet_url)
        if timestamp:
            time_datetime = timestamp.isoformat()
    return time_text, time_datetime


def _resolve_thread_context(
    context_author_handle: str | None,
    context_time_text: str | None,
    context_time_datetime: str | None,
    target_author_handle: str | None,
    target_time_text: str | None,
    target_time_datetime: str | None,
) -> tuple[str | None, str | None, str | None]:
    return (
        context_author_handle or target_author_handle,
        context_time_text or target_time_text,
        context_time_datetime or target_time_datetime,
    )


def _extract_article_status_url(article, author_handle: str | None) -> str | None:
    hrefs = [
        anchor.get_attribute("href") or ""
        for anchor in article.locator("a[href*='/status/']").all()
    ]
    candidates = []
    for href in hrefs:
        canonical = _canonical_status_url(href)
        if canonical:
            candidates.append(canonical)
    if not candidates:
        return None
    if author_handle:
        handle = author_handle.lstrip("@")
        for candidate in candidates:
            if f"/{handle}/status/" in candidate:
                return candidate
    return candidates[0]


def _has_thread_marker(article) -> bool:
    try:
        link_texts = article.locator("a").all_text_contents()
    except Exception:
        return False
    return any(THREAD_MARKER_RE.search(text or "") for text in link_texts)


def _select_thread_indices(
    entries: List[tuple[str | None, str | None, str | None]],
    target_idx: int | None,
    *,
    author_handle: str | None,
    time_text: str | None,
    anchor_time_datetime: str | None,
) -> List[int]:
    if target_idx is None or target_idx < 0 or target_idx >= len(entries):
        return []
    if not author_handle:
        return [target_idx]
    indices = [target_idx]
    idx = target_idx - 1
    while idx >= 0:
        handle, entry_time, entry_datetime = entries[idx]
        if handle != author_handle:
            break
        minutes = _minutes_since(entry_datetime, anchor_time_datetime)
        if minutes is not None:
            if 0 <= minutes <= THREAD_MAX_MINUTES:
                indices.append(idx)
                idx -= 1
                continue
            break
        if time_text and entry_time == time_text:
            indices.append(idx)
            idx -= 1
            continue
        break
    return sorted(indices)


def _is_timestamp_line(line: str) -> bool:
    lower = line.lower()
    if not TIME_RE.search(line):
        return False
    if not ("am" in lower or "pm" in lower or "·" in line or re.search(r"\b20\d{2}\b", lower)):
        return False
    return _is_metric_only_line(line)


def _is_keyword_stat(line: str) -> bool:
    lower = line.lower()
    if not _is_metric_only_line(line):
        return False
    return any(keyword in lower for keyword in STAT_KEYWORDS)


def _is_numeric_stat(line: str) -> bool:
    if line == "·":
        return True
    if STAT_NUMBER_RE.match(line):
        return True
    lower = line.lower()
    return lower.startswith("read ") and "repl" in lower


def _is_show_more_line(line: str) -> bool:
    return line.strip().lower() in SHOW_MORE_LABELS_NORMALIZED


def _previous_nonblank_line(lines: List[str], idx: int) -> str | None:
    for prev_idx in range(idx - 1, -1, -1):
        candidate = lines[prev_idx].strip()
        if candidate:
            return lines[prev_idx]
    return None


def _normalize_platform_text(text: str) -> str:
    return " ".join(text.strip().lower().split()).rstrip(" .!?:;")


def _is_strong_platform_boilerplate_line(line: str) -> bool:
    normalized = _normalize_platform_text(line)
    return any(phrase in normalized for phrase in PLATFORM_PROMO_STRONG_PHRASES) and _is_platform_promo_sequence(
        normalized
    )


def _is_platform_boilerplate_line(lines: List[str], idx: int) -> bool:
    normalized = _normalize_platform_text(lines[idx])
    if not normalized:
        return False
    if _is_strong_platform_boilerplate_line(lines[idx]):
        return True
    if normalized not in PLATFORM_PROMO_WEAK_PHRASES:
        return False

    for previous in reversed(lines[:idx]):
        if not previous:
            continue
        return _is_strong_platform_boilerplate_line(previous)
    return False


def _is_metric_tail_context_line(line: str | None) -> bool:
    if not line:
        return False
    normalized = _normalize_platform_text(line)
    stripped = line.strip()
    return (
        _is_timestamp_line(line)
        or _is_keyword_stat(line)
        or _is_numeric_stat(line)
        or normalized in METRIC_TAIL_MARKERS
        or normalized in REPLY_CONTROL_PROMPTS
        or normalized == "accounts"
        or normalized.endswith("can reply")
        or bool(HANDLE_ONLY_RE.match(stripped))
    )


def _is_contextual_platform_tail_line(lines: List[str], idx: int) -> bool:
    stripped = lines[idx].strip()
    normalized = _normalize_platform_text(stripped)
    if not normalized:
        return False

    previous = _previous_nonblank_line(lines, idx)
    previous_normalized = _normalize_platform_text(previous) if previous else ""

    if normalized in METRIC_TAIL_MARKERS:
        return _is_metric_tail_context_line(previous)
    if normalized in REPLY_CONTROL_PROMPTS:
        return _is_metric_tail_context_line(previous)
    if normalized.endswith("can reply"):
        return _is_metric_tail_context_line(previous)
    if HANDLE_ONLY_RE.match(stripped):
        return previous_normalized == "accounts"
    if normalized == "accounts":
        return previous_normalized in REPLY_CONTROL_PROMPTS
    return False


def _is_platform_promo_sequence(text: str) -> bool:
    normalized = _normalize_platform_text(text)
    if not normalized:
        return False

    while normalized:
        matched = False
        for phrase in PLATFORM_PROMO_ALL_PHRASES:
            if normalized == phrase:
                return True
            if normalized.startswith(f"{phrase} "):
                normalized = normalized[len(phrase) + 1 :].lstrip()
                matched = True
                break
        if not matched:
            return False

    return True


def _strip_platform_boilerplate_tail(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        return ""

    lowered = stripped.lower()
    for phrase in PLATFORM_PROMO_STRONG_PHRASES:
        search_from = len(lowered)
        while True:
            start = lowered.rfind(phrase, 0, search_from)
            if start < 0:
                break
            prefix = stripped[:start].rstrip()
            if prefix and prefix[-1] not in ".!?\n":
                search_from = start
                continue
            suffix = stripped[start:]
            if _is_platform_promo_sequence(suffix):
                return prefix
            search_from = start

    return stripped


def _strip_compact_metric_tail_line(line: str) -> str:
    match = COMPACT_TIMESTAMP_TAIL_RE.search(line)
    if not match:
        return line

    tail = match.group("tail")
    if not tail.strip():
        return line[: match.start()].rstrip()

    probe = tail.replace("·", " ").lower()
    if any(hint in probe for hint in COMPACT_METRIC_TAIL_HINTS):
        return line[: match.start()].rstrip()
    return line


def _format_compact_poll_line(line: str) -> str:
    poll_match = POLL_METADATA_RE.search(line)
    if not poll_match:
        return line

    before_poll_meta = line[: poll_match.start()].rstrip()
    question_idx = before_poll_meta.rfind("?")
    if question_idx < 0:
        return line

    intro = before_poll_meta[: question_idx + 1].rstrip()
    options_blob = before_poll_meta[question_idx + 1 :].strip()
    option_matches = list(POLL_OPTION_RESULT_RE.finditer(options_blob))
    if len(option_matches) < 2:
        return line

    options: List[tuple[str, str]] = []
    for option_match in option_matches:
        label = option_match.group("label").strip(" \t-–—:;")
        percent = option_match.group("percent")
        if not label:
            return line
        options.append((label, percent))

    metadata = (
        f"{poll_match.group('count')} "
        f"{poll_match.group('label').lower()} · "
        f"{poll_match.group('remaining').strip()}"
    )

    return "\n".join(
        [
            intro,
            "",
            *(f"- {label}: {percent}" for label, percent in options),
            "",
            metadata,
        ]
    )


def _normalize_compact_poll_results(text: str) -> str:
    lines: List[str] = []
    changed = False
    for line in text.splitlines():
        formatted = _format_compact_poll_line(line)
        if formatted != line:
            changed = True
        lines.extend(formatted.splitlines())
    if not changed:
        return text
    return "\n".join(_collapse_blank_lines(lines))


def _is_metric_only_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    lowered = stripped.lower()
    if "http://" in lowered or "https://" in lowered:
        return False
    tokens = [token.lower() for token in METRIC_TOKEN_RE.findall(lowered)]
    if not tokens:
        return False

    has_word = False
    for token in tokens:
        if METRIC_NUMBER_TOKEN_RE.match(token):
            continue
        if token in METRIC_WORD_TOKENS:
            has_word = True
            continue
        return False

    return has_word or all(METRIC_NUMBER_TOKEN_RE.match(token) for token in tokens)


def _collapse_blank_lines(lines: List[str]) -> List[str]:
    collapsed: List[str] = []
    previous_blank = True
    for line in lines:
        if not line:
            if previous_blank:
                continue
            collapsed.append("")
            previous_blank = True
            continue
        collapsed.append(line)
        previous_blank = False
    if collapsed and not collapsed[-1]:
        collapsed.pop()
    return collapsed


# X renders the reply composer inside the post, ahead of archived media.
REPLY_METRICS_RE = re.compile(
    r"^(?:00:00\n\n)?(?:·\n)?[\d.,]+[KMB]?\nViews\n"
    r"(?:(?:[\d.,]+[KMB]?|Relevant|View quotes|You can reply to this post)?\n)*"
    r"(?:Replying to @[^\n]+|Post your reply)\n+Reply$",
    re.MULTILINE,
)


def strip_reply_metrics(text: str) -> str:
    """Remove complete X metric panels, preserving numbers in the post."""
    return REPLY_METRICS_RE.sub("", text)


def strip_tweet_stats(text: str) -> str:
    """Remove trailing blocks with metrics (views, likes, time, etc.)."""
    lines = [line.strip() for line in strip_reply_metrics(text).splitlines()]
    lines = _collapse_blank_lines(lines)

    while lines and not lines[-1]:
        lines.pop()

    while lines and (
        _is_timestamp_line(lines[-1])
        or _is_keyword_stat(lines[-1])
        or _is_numeric_stat(lines[-1])
        or _is_show_more_line(lines[-1])
        or _is_platform_boilerplate_line(lines, len(lines) - 1)
        or _is_contextual_platform_tail_line(lines, len(lines) - 1)
    ):
        lines.pop()
        while lines and not lines[-1]:
            lines.pop()

    cleaned = _strip_platform_boilerplate_tail("\n".join(lines)).strip()
    cleaned = "\n".join(
        _strip_compact_metric_tail_line(line).rstrip()
        for line in cleaned.splitlines()
    )
    return _normalize_compact_poll_results(cleaned).strip()


def _text_quality(text: str) -> tuple[int, int]:
    return (text.count("\n"), len(text))


def _prefer_richer_text(current: str | None, candidate: str | None) -> str | None:
    if not candidate:
        return current
    if not current:
        return candidate
    if _text_quality(candidate) > _text_quality(current):
        return candidate
    return current


def _insert_quote_separator(text: str, quoted_url: str | None = None) -> str:
    """Insert a Markdown horizontal rule before quote markers."""
    lines = text.splitlines()
    out: List[str] = []
    inserted_link = False
    in_inline_quote = False

    def append_quote_heading() -> None:
        nonlocal inserted_link
        if not out or out[-1].strip() != "---":
            if out and out[-1].strip():
                out.append("")
            out.append("---")
        if quoted_url and not inserted_link:
            out.append(f"[View quoted tweet]({quoted_url})")
            inserted_link = True
        if out and out[-1].strip():
            out.append("")
        out.append(QUOTED_TWEET_HEADING)

    for line in lines:
        stripped = line.strip()
        if in_inline_quote:
            if not stripped:
                out.append("")
                in_inline_quote = False
                continue
            if stripped.startswith(("[![", "![")):
                in_inline_quote = False
                out.append(line)
                continue
            if stripped.startswith("> "):
                out.append(stripped[2:].strip())
                continue
            out.append(stripped)
            continue

        inline_match = INLINE_QUOTED_TWEET_RE.search(line)
        if inline_match is not None:
            before = line[: inline_match.start()].rstrip()
            quoted = line[inline_match.end() :].strip()
            if before:
                out.append(before)
            append_quote_heading()
            if quoted:
                out.append("")
                out.append(quoted)
                in_inline_quote = True
            continue

        if stripped.lower() in QUOTE_MARKERS:
            append_quote_heading()
            continue
        out.append(line)

    return "\n".join(out)


def _insert_media_before_quote(text: str, media_lines: List[str]) -> str:
    if not media_lines:
        return text
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.lower() in QUOTE_MARKERS or stripped == QUOTED_TWEET_HEADING:
            insert_at = idx
            for j in range(idx - 1, -1, -1):
                if lines[j].strip() == "---":
                    insert_at = j
                    break
            block: List[str] = []
            if insert_at > 0 and lines[insert_at - 1].strip():
                block.append("")
            block.extend(media_lines)
            block.append("")
            lines = lines[:insert_at] + block + lines[insert_at:]
            return "\n".join(lines)
    return text


def _is_after_quote_marker(img, root) -> bool:
    if root is None:
        return False
    try:
        return bool(
            img.evaluate(
                f"""
                (el, root) => {{
                    const markers = new Set([{QUOTE_MARKERS_JS}]);
                    const walker = document.createTreeWalker(
                        root,
                        NodeFilter.SHOW_TEXT
                    );
                    let quoteEl = null;
                    while (walker.nextNode()) {{
                        const value = walker.currentNode.nodeValue || "";
                        const text = value.trim().toLowerCase();
                        if (markers.has(text)) {{
                            quoteEl = walker.currentNode.parentElement;
                            break;
                        }}
                    }}
                    if (!quoteEl) return false;
                    const pos = el.compareDocumentPosition(quoteEl);
                    return !!(pos & Node.DOCUMENT_POSITION_PRECEDING);
                }}
                """,
                root,
            )
        )
    except Exception:
        return False

def _canonical_status_url(href: str | None) -> str | None:
    """Normalize a tweet URL by dropping suffixes (/photo, /analytics...)."""
    if not href or "/status/" not in href:
        return None
    absolute = href
    if not href.startswith(("http://", "https://")):
        absolute = urljoin("https://x.com", href)
    parsed = urlparse(absolute)
    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) >= 4 and segments[0] == "i" and segments[1] == "web" and segments[2] == "status":
        status_id = segments[3]
        if not status_id:
            return None
        return f"https://x.com/i/web/status/{status_id}"
    if len(segments) < 3 or segments[1] != "status":
        return None
    user = segments[0]
    status_id = segments[2]
    if not user or not status_id:
        return None
    return f"https://x.com/{user}/status/{status_id}"


def _status_id_from_url(url: str | None) -> str | None:
    if not url or "/status/" not in url:
        return None
    parsed = urlparse(url)
    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) >= 4 and segments[0] == "i" and segments[1] == "web" and segments[2] == "status":
        return segments[3] or None
    if len(segments) >= 3 and segments[1] == "status":
        return segments[2] or None
    return None


def _handle_from_status_url(url: str | None) -> str | None:
    canonical = _canonical_status_url(url)
    if not canonical:
        return None
    parsed = urlparse(canonical)
    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) >= 4 and segments[0] == "i" and segments[1] == "web":
        return None
    if len(segments) < 3 or segments[1] != "status":
        return None
    handle = segments[0].strip().lstrip("@")
    return f"@{handle.lower()}" if handle else None


def _normalize_handle_for_match(handle: str | None) -> str | None:
    if not handle:
        return None
    cleaned = handle.strip().lstrip("@")
    return f"@{cleaned.lower()}" if cleaned else None


def _find_rest_id(payload: object) -> str | None:
    if isinstance(payload, dict):
        if "rest_id" in payload and payload["rest_id"]:
            return str(payload["rest_id"])
        for value in payload.values():
            found = _find_rest_id(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_rest_id(item)
            if found:
                return found
    return None


def _find_quoted_status_id(payload: object) -> str | None:
    if isinstance(payload, dict):
        if payload.get("quoted_status_id_str"):
            return str(payload["quoted_status_id_str"])
        if payload.get("quoted_status_id"):
            return str(payload["quoted_status_id"])
        if "quoted_status_result" in payload:
            found = _find_rest_id(payload["quoted_status_result"])
            if found:
                return found
        for value in payload.values():
            found = _find_quoted_status_id(value)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_quoted_status_id(item)
            if found:
                return found
    return None


def _find_tweet_result_by_rest_id(payload: object, rest_id: str | None) -> dict | None:
    if not rest_id:
        return None
    if isinstance(payload, dict):
        if payload.get("__typename") == "Tweet" and str(payload.get("rest_id") or "") == rest_id:
            return payload
        for value in payload.values():
            found = _find_tweet_result_by_rest_id(value, rest_id)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_tweet_result_by_rest_id(item, rest_id)
            if found:
                return found
    return None


def _iter_tweet_results(payload: object):
    if isinstance(payload, dict):
        if payload.get("__typename") == "Tweet" and payload.get("rest_id"):
            yield payload
        for value in payload.values():
            yield from _iter_tweet_results(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _iter_tweet_results(item)


def _last_self_thread_status_id(
    payload: object | None,
    status_id: str,
    author_handle: str | None,
) -> str:
    """Follow same-author reply links and return the last status in the chain."""
    if not payload or not author_handle:
        return status_id
    parent_by_id = _same_author_reply_links(payload, author_handle)
    if status_id not in parent_by_id:
        return status_id
    current = status_id
    seen = {current}
    while True:
        children = [
            tweet_id
            for tweet_id, parent_id in parent_by_id.items()
            if parent_id == current and tweet_id not in seen
        ]
        if not children:
            return current
        current = max(children, key=lambda value: int(value) if value.isdigit() else 0)
        seen.add(current)


def _same_author_reply_links(payload: object, author_handle: str) -> dict[str, str | None]:
    expected_handle = author_handle.lstrip("@").casefold()
    parent_by_id: dict[str, str | None] = {}
    for result in _iter_tweet_results(payload):
        user = result.get("core", {}).get("user_results", {}).get("result", {})
        user_core = (user.get("core") or {}) if isinstance(user, dict) else {}
        user_legacy = (user.get("legacy") or {}) if isinstance(user, dict) else {}
        screen_name = user_core.get("screen_name") or user_legacy.get("screen_name")
        if not screen_name or str(screen_name).casefold() != expected_handle:
            continue
        rest_id = str(result.get("rest_id") or "")
        if not rest_id:
            continue
        legacy = result.get("legacy") or {}
        parent_id = (
            legacy.get("in_reply_to_status_id_str")
            or legacy.get("in_reply_to_status_id")
            or (result.get("reply_to_results") or {}).get("rest_id")
        )
        if parent_id or rest_id not in parent_by_id:
            parent_by_id[rest_id] = str(parent_id) if parent_id else None
    return parent_by_id


def _same_author_ancestor_ids(
    payload: object, status_id: str | None, author_handle: str | None,
) -> list[str]:
    if not status_id or not author_handle:
        return []
    parents = _same_author_reply_links(payload, author_handle)
    chain = [status_id]
    parent = parents.get(status_id)
    while parent in parents and parent not in chain:
        chain.append(parent)
        parent = parents[parent]
    return list(reversed(chain)) if len(chain) > 1 else []


def _reply_parent_url_from_payload(payload: object | None, tweet_url: str) -> str | None:
    if payload is None:
        return None
    tweet_id = _status_id_from_url(tweet_url)
    tweet_result = _find_tweet_result_by_rest_id(payload, tweet_id)
    if not tweet_result:
        return None
    legacy = tweet_result.get("legacy") or {}
    if not isinstance(legacy, dict):
        return None
    parent_id = legacy.get("in_reply_to_status_id_str") or legacy.get("in_reply_to_status_id")
    if not parent_id:
        return None
    parent_id = str(parent_id)
    if tweet_id and parent_id == tweet_id:
        return None
    parent_screen_name = legacy.get("in_reply_to_screen_name")
    if parent_screen_name:
        return f"https://x.com/{parent_screen_name}/status/{parent_id}"
    return f"https://x.com/i/web/status/{parent_id}"


def _quoted_url_from_graphql_id(quoted_id: str | None, tweet_url: str) -> str | None:
    if not quoted_id:
        return None
    tweet_id = _status_id_from_url(tweet_url)
    if tweet_id and quoted_id == tweet_id:
        return None
    return f"https://x.com/i/web/status/{quoted_id}"


def _pick_quoted_tweet_url(hrefs: List[str], tweet_url: str) -> str | None:
    tweet_canonical = _canonical_status_url(tweet_url) or tweet_url.rstrip("/")
    seen = {tweet_canonical.lower()}
    for href in hrefs:
        canonical = _canonical_status_url(href)
        if not canonical:
            continue
        lower = canonical.lower()
        if lower in seen:
            continue
        return canonical
    return None


def _extract_quoted_tweet_url(article, tweet_url: str) -> str | None:
    hrefs = [
        anchor.get_attribute("href") or ""
        for anchor in article.locator("a[href*='/status/']").all()
    ]
    return _pick_quoted_tweet_url(hrefs, tweet_url)


def _has_quote_marker(text: str) -> bool:
    return any(line.strip().lower() in QUOTE_MARKERS for line in text.splitlines()) or bool(
        INLINE_QUOTED_TWEET_RE.search(text)
    )


def _embedded_thread_detail(html: str, tweet_id: str) -> dict | None:
    """Read the serialized conversation in X's streamed document as JSON."""
    from bs4 import BeautifulSoup

    for script in BeautifulSoup(html, "html.parser").find_all("script"):
        source = script.string or ""
        if "threaded_conversation_with_injections_v2" not in source:
            continue
        for match in re.finditer(r'"(?=\{\\")(?:[^"\\]|\\.)*"', source):
            # X serializes inline JavaScript strings with hex escapes for HTML.
            encoded = re.sub(r'(\\\\)|\\x([0-9a-fA-F]{2})',
                             lambda m: m[1] or '\\u00' + m[2], match.group())
            if "threaded_conversation_with_injections_v2" not in encoded:
                continue
            with suppress(ValueError):
                payload = json.loads(json.loads(encoded))
                if any(str(tweet["rest_id"]) == tweet_id for tweet in _iter_tweet_results(payload)):
                    return payload
    return None


def _exact_tweet_selector(tweet_id: str, *, container: str = "main article") -> str:
    permalink = f"a[href$='/status/{tweet_id}']"
    edit_history = f"a[href$='/status/{tweet_id}/history']"
    date_label = '[0-9]{1,2}:[0-9]{2} [AP]M · [A-Za-z]{3} [0-9]{1,2}, [0-9]{4}'
    return (
        f'{container}:has({permalink} time, {permalink}:text-matches("^{date_label}$"), '
        f'{edit_history}):visible'
    )


def _attach_quoted_status_listener(page) -> dict[str, str | None]:
    quoted: dict[str, str | None] = {"id": None}

    def handle_response(response) -> None:
        if quoted["id"]:
            return
        url = response.url
        if "TweetResultByRestId" not in url and "TweetDetail" not in url:
            return
        try:
            payload = response.json()
        except Exception:
            return
        found = _find_quoted_status_id(payload)
        if found:
            quoted["id"] = found

    page.on("response", handle_response)
    return quoted


def _attach_tweet_detail_listener(page) -> dict[str, object | None]:
    detail: dict[str, object | None] = {"payload": None}

    def handle_response(response) -> None:
        if detail["payload"] is not None:
            return
        url = response.url
        if "TweetDetail" not in url:
            return
        try:
            payload = response.json()
        except Exception:
            return
        detail["payload"] = payload

    page.on("response", handle_response)
    return detail


def _extract_thread_ids_from_payload(
    payload: object | None,
    *,
    author_handle: str | None,
    anchor_time_datetime: str | None,
) -> List[str]:
    if not payload or not author_handle:
        return []
    handle = author_handle.lstrip("@").lower()
    anchor_dt = _parse_iso_datetime(anchor_time_datetime)
    if isinstance(payload, dict):
        data = payload.get("data") or {}
        convo = data.get("threaded_conversation_with_injections_v2") or {}
        instructions = convo.get("instructions") or []
    else:
        return []

    entries = []
    for inst in instructions:
        if isinstance(inst, dict) and inst.get("type") == "TimelineAddEntries":
            entries = inst.get("entries") or []
            break

    thread_ids: List[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        content = entry.get("content") or {}
        item = content.get("itemContent") or {}
        tweet_result = item.get("tweet_results", {}).get("result", {})
        if not isinstance(tweet_result, dict) or tweet_result.get("__typename") != "Tweet":
            continue
        user = tweet_result.get("core", {}).get("user_results", {}).get("result", {})
        user_core = (user.get("core") or {}) if isinstance(user, dict) else {}
        screen_name = user_core.get("screen_name")
        if not screen_name or screen_name.lower() != handle:
            continue
        created_at = tweet_result.get("legacy", {}).get("created_at")
        created_dt = _parse_twitter_created_at(created_at)
        minutes = _minutes_between(created_dt, anchor_dt)
        if minutes is not None and (minutes < 0 or minutes > THREAD_MAX_MINUTES):
            continue
        rest_id = tweet_result.get("rest_id")
        if rest_id:
            thread_ids.append(str(rest_id))
    return thread_ids


def _split_image_urls(image_urls: List[str]) -> Tuple[Optional[str], List[str]]:
    avatar = None
    media: List[str] = []
    for url in image_urls:
        if "profile_images" in url:
            if avatar is None:
                avatar = url
            continue
        media.append(url)
    return avatar, media


def _emoji_from_twimg_url(url: str) -> str | None:
    match = TWIMG_EMOJI_PATH_RE.search(urlparse(url).path)
    if not match:
        return None

    codepoints = []
    for part in match.group(1).split("-"):
        try:
            codepoints.append(int(part, 16))
        except ValueError:
            return None
    if not codepoints:
        return None
    return "".join(chr(codepoint) for codepoint in codepoints)


def _strip_media_params(url: str) -> str:
    if "pbs.twimg.com/media" not in url:
        return url
    parsed = urlparse(url)
    params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() == "format"
    ]
    clean_query = urlencode(params, doseq=True)
    return urlunparse(parsed._replace(query=clean_query))


def _carousel_markdown(urls: List[str]) -> str:
    """Keep the original horizontal sequence and aspect ratios of X slides."""
    links = []
    for index, url in enumerate(urls, 1):
        safe = html.escape(_strip_media_params(url), quote=True)
        links.append(
            f'<a href="{safe}" style="flex:none">'
            f'<img src="{safe}" alt="Slide {index} of {len(urls)}" '
            'style="height:min(72vh,720px);width:auto;max-width:none;display:block;margin:0">'
            '</a>'
        )
    return (
        '<div class="tweet-carousel" tabindex="0" role="region" aria-label="Image carousel" '
        'style="display:flex;overflow-x:auto;max-width:100%;gap:3px">'
        + "".join(links) + "</div>"
    )


def _carousel_urls(article) -> list[str]:
    return article.evaluate("""root => {
        const gallery = root.querySelector('[style*="--x-carousel-bleed-limit"]');
        if (!gallery) return [];
        return Array.from(gallery.querySelectorAll('a[href*="/photo/"] img'),
                          image => image.src);
    }""")


def _media_markdown_lines(
    media_urls: List[str], carousel: Sequence[str] = (),
) -> List[str]:
    if len(carousel) > 1 and list(carousel) == media_urls:
        return [_carousel_markdown(media_urls)]
    lines: List[str] = []
    for idx, image_url in enumerate(media_urls, start=1):
        emoji = _emoji_from_twimg_url(image_url)
        if emoji:
            lines.append(emoji)
            continue
        clean_url = _strip_media_params(image_url)
        lines.append(f"[![image {idx}]({clean_url})]({clean_url})")
    return lines


def _markdown_escape_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("*", "\\*")
        .replace("_", "\\_")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _x_article_classes(tag) -> set[str]:
    classes = tag.get("class") or []
    return {str(value) for value in classes}


def _has_x_article_class(classes: set[str], name: str) -> bool:
    return any(class_name == name or class_name.startswith(f"{name}-") for class_name in classes)


def _is_x_article_block(tag) -> bool:
    if getattr(tag, "name", None) is None:
        return False
    if tag.get("data-testid") in {"tex-block", "tweetPhoto", "videoComponent"}:
        return True
    classes = _x_article_classes(tag)
    return any(
        _has_x_article_class(classes, class_name)
        for class_name in (
            "longform-unstyled",
            "longform-header-two",
            "longform-blockquote",
            "longform-unordered-list-item",
        )
    )


def _has_x_article_block_ancestor(tag, *, root) -> bool:
    parent = tag.parent
    while parent is not None and parent is not root:
        if _is_x_article_block(parent):
            return True
        parent = getattr(parent, "parent", None)
    return False


def _x_article_inline_markdown(node) -> str:
    from bs4 import NavigableString

    if isinstance(node, NavigableString):
        text = str(node).replace("\xa0", " ")
        if not text.strip():
            return ""
        return _markdown_escape_text(text)
    if getattr(node, "name", None) is None:
        return ""
    if node.name == "br":
        return "\n"
    if node.get("aria-hidden") == "true":
        return ""
    if node.name in {"script", "style", "svg", "math"}:
        return ""

    content = "".join(_x_article_inline_markdown(child) for child in node.children)
    if not content:
        return ""

    href = (node.get("href") or "").strip()
    style = (node.get("style") or "").lower()
    if "font-weight: bold" in style:
        content = f"**{content}**"
    if "font-style: italic" in style:
        content = f"*{content}*"
    if node.name == "a" and href:
        content = f"[{content.strip()}]({href})"
    return content


def _clean_x_article_inline(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    return text.strip()


def _x_article_media_url(block) -> str | None:
    image = block.find("img", src=True)
    if image is None:
        return None
    src = str(image.get("src") or "").strip()
    if not src or "profile_images" in src:
        return None
    if "twimg.com" not in src:
        return None
    return _strip_media_params(src)


def _x_article_media_markdown(block, image_index: int) -> str | None:
    media_url = _x_article_media_url(block)
    if not media_url:
        return None
    return f"[![image {image_index}]({media_url})]({media_url})"


def _x_article_tex_markdown(block) -> str:
    annotation = block.find("annotation", attrs={"encoding": "application/x-tex"})
    if annotation is not None:
        tex = annotation.get_text("", strip=True)
        if tex:
            return f"$$\n{tex}\n$$"
    return _clean_x_article_inline(block.get_text(" ", strip=True))


def _append_x_article_block(lines: List[str], block_text: str) -> None:
    if not block_text:
        return
    if lines and lines[-1] != "":
        lines.append("")
    lines.append(block_text)


def _extract_x_article_markdown_from_html(html_text: str) -> str | None:
    """Extract Markdown only from X posts rendered as long-form Articles."""
    if not html_text or "twitterArticleRichTextView" not in html_text:
        return None

    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return None

    soup = BeautifulSoup(html_text, "html.parser")
    rich_root = soup.select_one('[data-testid="twitterArticleRichTextView"]')
    title_el = soup.select_one('[data-testid="twitter-article-title"]')
    if rich_root is None or title_el is None:
        return None

    title = _clean_x_article_inline(title_el.get_text(" ", strip=True))
    lines: List[str] = []
    image_index = 1

    for media_block in soup.select('[data-testid="tweetPhoto"], [data-testid="videoComponent"]'):
        if media_block.find_parent(attrs={"data-testid": "twitterArticleRichTextView"}):
            continue
        media_markdown = _x_article_media_markdown(media_block, image_index)
        if media_markdown:
            lines.extend([media_markdown, ""])
            image_index += 1
            break

    if title:
        lines.extend([f"## {title}", ""])

    blocks = [
        tag
        for tag in rich_root.find_all(_is_x_article_block)
        if not _has_x_article_block_ancestor(tag, root=rich_root)
    ]
    previous_was_list = False
    seen_media_urls: set[str] = set()
    content_text_chars = 0

    for block in blocks:
        classes = _x_article_classes(block)
        data_testid = block.get("data-testid")
        block_text = ""
        current_is_list = False

        if data_testid in {"tweetPhoto", "videoComponent"}:
            media_url = _x_article_media_url(block)
            if not media_url or media_url in seen_media_urls:
                continue
            seen_media_urls.add(media_url)
            block_text = f"[![image {image_index}]({media_url})]({media_url})"
            image_index += 1
        elif data_testid == "tex-block":
            block_text = _x_article_tex_markdown(block)
        elif _has_x_article_class(classes, "longform-header-two"):
            text = _clean_x_article_inline(_x_article_inline_markdown(block))
            if not text:
                continue
            content_text_chars += len(text)
            block_text = f"## {text}"
        elif _has_x_article_class(classes, "longform-blockquote"):
            text = _clean_x_article_inline(_x_article_inline_markdown(block))
            if not text:
                continue
            content_text_chars += len(text)
            block_text = "\n".join(f"> {line}" for line in text.splitlines())
        elif _has_x_article_class(classes, "longform-unordered-list-item"):
            text = _clean_x_article_inline(_x_article_inline_markdown(block))
            if not text:
                continue
            content_text_chars += len(text)
            block_text = f"- {text}"
            current_is_list = True
        else:
            block_text = _clean_x_article_inline(_x_article_inline_markdown(block))
            content_text_chars += len(block_text)

        if not block_text:
            continue
        if current_is_list:
            if lines and lines[-1] != "" and not previous_was_list:
                lines.append("")
            lines.append(block_text)
        else:
            _append_x_article_block(lines, block_text)
            lines.append("")
        previous_was_list = current_is_list

    while lines and lines[-1] == "":
        lines.pop()
    if content_text_chars < 40:
        return None
    markdown = "\n".join(lines).strip()
    return markdown or None


def _resolve_storage_state(storage_state: Path | None) -> Path | None:
    # The storage_state avoids X's login wall when opening the tweet.
    if storage_state is None:
        return None
    path = storage_state.expanduser()
    if not path.exists():
        raise XAuthenticationError(
            "The saved X session file is missing. "
            "Run utils/create_x_state.py to generate it."
        )
    return path


def _locate_tweet_article(page, tweet_url: str | None = None, *, timeout_ms: int = 15000):
    tweet_id = _status_id_from_url(tweet_url)
    try:
        if tweet_id:
            exact = page.locator(_exact_tweet_selector(
                tweet_id, container=":is(article, div[data-testid='tweet']:not(article *))",
            ))
            exact.first.wait_for(state="visible", timeout=timeout_ms)
            if exact.count() == 1:
                return exact.first
            raise RuntimeError("Multiple articles match the exact post permalink.")
        else:
            page.wait_for_selector("article, div[data-testid='tweet']", timeout=timeout_ms)
    except PlaywrightTimeoutError:
        return None
    article = page.locator("article")
    if article.count() > 0:
        return article.first
    tweet = page.locator("div[data-testid='tweet']")
    if tweet.count() > 0:
        return tweet.first
    return None


def _extract_primary_link(article, tweet_url: str) -> str | None:
    """Returns the first external link (expanded/full/href) pointing to http(s), excluding the tweet itself."""
    seen: set[str] = set()
    tweet_lower = tweet_url.rstrip("/").lower()
    for anchor in article.locator("a").all():
        href = anchor.get_attribute("href") or ""
        expanded = (
            anchor.get_attribute("data-expanded-url")
            or anchor.get_attribute("data-full-url")
            or href
        )
        href = (expanded or "").strip()
        if not href:
            continue
        # Keep only http(s) links
        if not href.startswith(("http://", "https://")):
            continue
        candidate = href.rstrip("/")
        lower = candidate.lower()
        if lower == tweet_lower or lower in seen:
            continue
        seen.add(lower)
        return candidate
    return None


def _extract_link_card(article, external_link: str | None) -> LinkCard | None:
    if not external_link:
        return None

    normalized_link = _normalize_link_for_match(external_link)
    link_domains = _domain_variants(external_link)
    for anchor in article.locator("a").all():
        href = anchor.get_attribute("href") or ""
        expanded = (
            anchor.get_attribute("data-expanded-url")
            or anchor.get_attribute("data-full-url")
            or href
        )
        candidate = (expanded or "").strip()
        if not candidate.startswith(("http://", "https://")):
            continue
        if _normalize_link_for_match(candidate) != normalized_link:
            continue

        try:
            raw_text = anchor.inner_text(timeout=1000)
        except Exception:
            raw_text = ""

        text_lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        domain = None
        title = None
        description = None
        if text_lines:
            for idx, line in enumerate(text_lines):
                line_domain = _line_domain(line)
                if line_domain and line_domain in link_domains:
                    domain = line_domain
                    if idx == 0:
                        if idx + 1 < len(text_lines):
                            title = text_lines[idx + 1]
                        if idx + 2 < len(text_lines):
                            description = " ".join(text_lines[idx + 2 :])
                    else:
                        title = text_lines[idx - 1]
                        if idx + 1 < len(text_lines):
                            description = " ".join(text_lines[idx + 1 :])
                    break

        if domain is None:
            domain = next(iter(_domain_variants(candidate)), None)

        image_url = None
        for img in anchor.locator("img").all():
            src = img.get_attribute("src") or ""
            if not src or _emoji_from_twimg_url(src):
                continue
            image_url = src
            break

        if any([domain, title, description, image_url]):
            return LinkCard(
                domain=domain,
                title=title,
                description=description,
                image_url=image_url,
                url=external_link,
            )

    return None


def _extract_tweet_parts(
    article,
    tweet_url: str,
    *,
    page=None,
    quoted_status_id: str | None = None,
) -> TweetParts:
    anchor_handle = _anchor_handle_for_tweet(page, tweet_url) if page is not None else None
    author_name, author_handle = _extract_author_details(article)
    external_link = _extract_primary_link(article, tweet_url)
    link_card = _extract_link_card(article, external_link)

    quoted_tweet_url = None
    if quoted_status_id:
        quoted_tweet_url = _quoted_url_from_graphql_id(quoted_status_id, tweet_url)
    if not quoted_tweet_url:
        quoted_tweet_url = _extract_quoted_tweet_url(article, tweet_url)

    root_handle = None
    try:
        root_handle = article.element_handle()
    except PlaywrightTimeoutError:
        root_handle = None

    image_candidates: List[tuple[object, str]] = []
    seen: set[str] = set()
    for img in article.locator("img").all():
        src = img.get_attribute("src")
        candidate = None
        if src and "twimg.com" in src:
            candidate = src
        else:
            srcset = img.get_attribute("srcset")
            if srcset and "twimg.com" in srcset:
                parts = [p.strip() for p in srcset.split(",") if p.strip()]
                if parts:
                    candidate = parts[-1].split(" ")[0]
        if candidate and _emoji_from_twimg_url(candidate):
            continue
        if candidate and link_card and candidate == link_card.image_url:
            continue
        if candidate and candidate not in seen:
            seen.add(candidate)
            image_candidates.append((img, candidate))

    if page is not None:
        _expand_show_more(article, page)

    article_markdown = None
    try:
        article_html = article.evaluate("el => el.outerHTML")
        article_markdown = _extract_x_article_markdown_from_html(article_html)
    except Exception:
        article_markdown = None

    if article_markdown:
        body_text = article_markdown
    else:
        raw_text = _read_article_text(
            article,
            tweet_url,
            page=page,
            anchor_handle=anchor_handle,
        )
        body_text = strip_tweet_stats(
            strip_article_metric_preamble(
                strip_platform_inline_prompts(
                    normalize_inline_mention_breaks(rebuild_urls_from_lines(raw_text).strip()),
                    author_name=author_name,
                    author_handle=author_handle,
                ),
                author_handle=author_handle,
            )
        )
        body_text, text_link_card = _strip_link_card_from_body(
            body_text,
            external_link,
            link_card=link_card,
        )
        if text_link_card:
            existing_domain = link_card.domain if link_card else None
            use_text_domain = (
                not existing_domain
                or _domain_variants(existing_domain) <= {"t.co", "www.t.co"}
            )
            link_card = LinkCard(
                domain=(
                    text_link_card.domain
                    if use_text_domain
                    else existing_domain
                ),
                title=link_card.title if link_card and link_card.title else text_link_card.title,
                description=(
                    link_card.description
                    if link_card and link_card.description
                    else text_link_card.description
                ),
                image_url=link_card.image_url if link_card and link_card.image_url else None,
                url=link_card.url if link_card and link_card.url else text_link_card.url,
            )

    if link_card and (link_card.title or link_card.description) and not link_card.image_url:
        card_image_url = next(
            (candidate for _, candidate in image_candidates if "/card_img/" in candidate),
            None,
        )
        if card_image_url:
            link_card = LinkCard(
                domain=link_card.domain,
                title=link_card.title,
                description=link_card.description,
                image_url=card_image_url,
                url=link_card.url,
            )
            image_candidates = [
                (img, candidate)
                for img, candidate in image_candidates
                if candidate != card_image_url
            ]

    has_quote_marker = _has_quote_marker(body_text)
    body_text = _insert_quote_separator(
        body_text,
        quoted_tweet_url if has_quote_marker and quoted_tweet_url else None,
    )

    image_urls_main: List[str] = []
    image_urls_quoted: List[str] = []
    for img, candidate in image_candidates:
        if has_quote_marker and root_handle and _is_after_quote_marker(img, root_handle):
            image_urls_quoted.append(candidate)
        else:
            image_urls_main.append(candidate)

    avatar_url, media_urls = _split_image_urls(image_urls_main)
    _, quoted_media_urls = _split_image_urls(image_urls_quoted)
    carousel = _carousel_urls(article) if max(len(media_urls), len(quoted_media_urls)) > 1 else []
    main_media_lines = _media_markdown_lines(media_urls, carousel)
    quoted_media_lines = _media_markdown_lines(quoted_media_urls, carousel)
    if has_quote_marker and main_media_lines:
        body_text = _insert_media_before_quote(body_text, main_media_lines)
        main_media_lines = []

    media_present = bool(media_urls or quoted_media_urls)
    if article_markdown:
        trailing_media_lines = []
        media_present = media_present or "[![image " in article_markdown
    else:
        trailing_media_lines = quoted_media_lines if has_quote_marker else main_media_lines

    return TweetParts(
        author_name=author_name,
        author_handle=author_handle,
        body_text=body_text,
        avatar_url=avatar_url,
        trailing_media_lines=trailing_media_lines,
        media_present=media_present,
        external_link=external_link,
        link_card=link_card,
        is_article=bool(article_markdown),
    )


def _author_label_from_parts(parts: TweetParts) -> str:
    bits: List[str] = []
    if parts.author_name:
        bits.append(parts.author_name)
    if parts.author_handle:
        bits.append(parts.author_handle)
    return " ".join(bits) if bits else "Autor desconocido"


def _strip_leading_author_label(text: str, parts: TweetParts) -> str:
    if not text:
        return ""
    lines = text.splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)

    author_name = (parts.author_name or "").strip()
    author_handle = (parts.author_handle or "").strip()
    while lines:
        first = lines[0].strip()
        if author_name and first == author_name:
            lines.pop(0)
            continue
        if author_handle and first == author_handle:
            lines.pop(0)
            continue
        if author_name and author_handle and first.startswith(author_name) and author_handle in first:
            lines.pop(0)
            continue
        break
    return "\n".join(lines).strip()


def _append_tweet_content_lines(lines: List[str], parts: TweetParts, *, strip_author: bool = False) -> None:
    body_text = _strip_leading_author_label(parts.body_text, parts) if strip_author else parts.body_text
    if body_text:
        lines.extend(["", body_text])
    if parts.trailing_media_lines:
        lines.append("")
        lines.extend(parts.trailing_media_lines)
        lines.append("")
    if _should_append_external_link(body_text, parts.external_link):
        lines.extend(["", f"Original link: {parts.external_link}"])


def _reply_parent_contexts_markdown_lines(parent_contexts: Sequence[ReplyParentContext]) -> List[str]:
    if not parent_contexts:
        return []
    lines = ["", "#### En respuesta a"]
    for idx, parent_context in enumerate(parent_contexts):
        if idx > 0:
            lines.extend(["", "---"])
        link_label = "Ver tweet padre en X" if idx == len(parent_contexts) - 1 else "Ver tweet anterior en X"
        lines.extend(["", f"[{link_label}]({parent_context.url})"])
        if parent_context.parts is not None:
            lines.extend(["", f"**{_author_label_from_parts(parent_context.parts)}**"])
            _append_tweet_content_lines(lines, parent_context.parts, strip_author=True)
    return lines


def _load_tweet_detail_page(page, tweet_url: str) -> tuple[object | None, object | None]:
    detail = _attach_tweet_detail_listener(page)
    try:
        document = _navigate_to_tweet(page, tweet_url)
        _wait_with_log(page, WAIT_MS, "load the conversation tweet")
        _raise_if_access_issue(page)
        article = _locate_tweet_article(page, tweet_url)
        _raise_if_access_issue(page)
    except XAuthenticationError:
        raise
    except Exception:
        return None, detail.get("payload")
    payload = _read_tweet_detail(page, detail, document, tweet_url)
    return article, payload


def _read_tweet_detail(page, detail: dict, document, url: str) -> object | None:
    tweet_id = _status_id_from_url(url)
    payload = detail.get("payload")
    if _find_tweet_result_by_rest_id(payload, tweet_id):
        return payload
    if document is not None and tweet_id:
        payload = _embedded_thread_detail(document.text(), tweet_id)
        if payload is not None:
            return payload
    return detail.get("payload") or _wait_for_tweet_detail(page, TWEET_DETAIL_WAIT_MS)


def _extract_reply_parent_chain(
    page,
    *,
    tweet_url: str,
    first_parent_url: str | None,
    first_payload: object | None,
    max_depth: int = MAX_CONVERSATION_PARENTS,
) -> List[ReplyParentContext]:
    parent_url = first_parent_url or _reply_parent_url_from_payload(first_payload, tweet_url)
    if not parent_url:
        return []

    contexts: List[ReplyParentContext] = []
    seen_ids = {_status_id_from_url(tweet_url)}
    while parent_url and len(contexts) < max_depth:
        canonical_url = _canonical_status_url(parent_url) or parent_url
        parent_id = _status_id_from_url(canonical_url)
        if parent_id:
            if parent_id in seen_ids:
                break
            seen_ids.add(parent_id)

        article, payload = _load_tweet_detail_page(page, canonical_url)
        if article is None:
            contexts.append(ReplyParentContext(canonical_url))
            break

        try:
            parts = _extract_tweet_parts(article, canonical_url, page=page)
        except Exception:
            contexts.append(ReplyParentContext(canonical_url))
            break

        contexts.append(ReplyParentContext(canonical_url, parts=parts))
        next_parent_url = _reply_parent_url_from_payload(payload, canonical_url)
        if _is_self_thread_parent(parts, next_parent_url):
            break
        parent_url = next_parent_url

    contexts.reverse()
    return contexts


def _should_download_reply_chain(
    *,
    capture_source: str,
    posted_kind: str | None,
    parent_url: str | None,
    target_author_handle: str | None,
) -> bool:
    if not parent_url:
        return False
    if posted_kind == "reply":
        return True
    if capture_source != "liked":
        return False
    parent_handle = _handle_from_status_url(parent_url)
    target_handle = _normalize_handle_for_match(target_author_handle)
    return not (parent_handle and target_handle and parent_handle == target_handle)


def _is_self_thread_parent(parts: TweetParts, parent_url: str | None) -> bool:
    parent_handle = _handle_from_status_url(parent_url)
    current_handle = _normalize_handle_for_match(parts.author_handle)
    return bool(parent_handle and current_handle and parent_handle == current_handle)


def _normalize_link_for_match(url: str) -> str:
    return url.strip().rstrip("/").lower()


def _should_append_external_link(body_text: str, external_link: str | None) -> bool:
    if not external_link:
        return False
    if not body_text:
        return True
    normalized = _normalize_link_for_match(external_link)
    return normalized not in body_text.lower()


def _link_card_metadata(card: LinkCard | None) -> dict[str, object]:
    if not _is_meaningful_link_card(card):
        return {}
    return {
        "tweet_link_card_domain": card.domain or "",
        "tweet_link_card_title": card.title or "",
        "tweet_link_card_description": card.description or "",
        "tweet_link_card_image": card.image_url or "",
        "tweet_link_card_url": card.url or "",
    }


def _is_meaningful_link_card(card: LinkCard | None) -> bool:
    if card is None:
        return False
    return bool(card.title or card.description or card.image_url)


def _append_link_card_lines(lines: List[str], card: LinkCard | None) -> None:
    if not _is_meaningful_link_card(card):
        return

    lines.extend(
        [
            "",
            link_card_markdown(
                domain=card.domain,
                title=card.title,
                description=card.description,
                image_url=card.image_url,
                url=card.url,
            ),
        ]
    )


def _build_single_tweet_markdown(
    parts: TweetParts,
    tweet_url: str,
    *,
    capture_source: str = "liked",
    posted_kind: str | None = None,
    reply_parent_context: ReplyParentContext | None = None,
    reply_parent_contexts: Sequence[ReplyParentContext] | None = None,
    reply_parent_url: str | None = None,
) -> str:
    source = _normalize_capture_source(capture_source)
    kind = _normalize_posted_kind(posted_kind) if source == "posted" else None
    parent_contexts = list(reply_parent_contexts or [])
    if not parent_contexts and reply_parent_context is not None:
        parent_contexts = [reply_parent_context]
    if source != "liked" and kind != "reply":
        parent_contexts = []
        reply_parent_context = None
        reply_parent_url = None
    if parent_contexts:
        reply_parent_url = parent_contexts[-1].url
    title = _build_title(parts.author_name, parts.author_handle)
    front_matter: dict[str, object] = {
        "source": "tweet",
        "tweet_url": tweet_url,
        "tweet_capture_source": source,
    }
    if kind:
        front_matter["tweet_posted_kind"] = kind
    if reply_parent_url:
        front_matter["tweet_reply_to_url"] = reply_parent_url
        front_matter["tweet_reply_context_included"] = any(
            context.parts is not None for context in parent_contexts
        )
    if parent_contexts:
        front_matter["tweet_conversation_count"] = len(parent_contexts) + 1
    if parts.author_handle:
        front_matter["tweet_author"] = parts.author_handle
    if parts.author_name:
        front_matter["tweet_author_name"] = parts.author_name
    if parts.is_article:
        front_matter["tweet_content_type"] = "article"
    front_matter.update(_link_card_metadata(parts.link_card))

    md_lines = [
        *front_matter_block(front_matter).splitlines(),
        f"# {title}",
        "",
        f"[View on X]({tweet_url})",
    ]
    if parts.avatar_url:
        md_lines.extend(["", f"![avatar]({parts.avatar_url})"])

    parent_lines = _reply_parent_contexts_markdown_lines(parent_contexts)
    if parent_lines:
        md_lines.extend(parent_lines)
        response_heading = "Mi respuesta" if source == "posted" and kind == "reply" else "Tweet favorito"
        md_lines.extend(["", "---", "", f"#### {response_heading}"])

    _append_tweet_content_lines(md_lines, parts, strip_author=bool(parent_lines))
    _append_link_card_lines(md_lines, parts.link_card)

    markdown = "\n".join(md_lines).strip() + "\n"
    extra_metadata = {"tweet_id": _status_id_from_url(tweet_url) or ""}
    if parts.is_article:
        extra_metadata["docflow_post_url"] = tweet_url
    extra_metadata.update(_link_card_metadata(parts.link_card))

    return enrich_markdown_metadata(
        markdown,
        source_url=tweet_url,
        title=title,
        extra=extra_metadata,
    )


def _build_thread_markdown(
    thread_parts: List[tuple[str | None, TweetParts]],
    tweet_url: str,
    target_parts: TweetParts,
    *,
    author_handle: str | None,
    capture_source: str = "liked",
    posted_kind: str | None = None,
    reply_parent_contexts: Sequence[ReplyParentContext] | None = None,
) -> str:
    normalized_capture_source = _normalize_capture_source(capture_source)
    normalized_posted_kind = (
        _normalize_posted_kind(posted_kind) if normalized_capture_source == "posted" else None
    )
    parent_contexts = list(reply_parent_contexts or [])
    total_tweets = len(parent_contexts) + len(thread_parts)
    title = _build_title(target_parts.author_name, author_handle, kind="Thread")
    front_matter: dict[str, object] = {
        "source": "tweet",
        "tweet_url": tweet_url,
        "tweet_capture_source": normalized_capture_source,
        "tweet_thread": True,
        "tweet_thread_count": total_tweets,
    }
    if normalized_posted_kind:
        front_matter["tweet_posted_kind"] = normalized_posted_kind
    if author_handle:
        front_matter["tweet_author"] = author_handle
    if target_parts.author_name:
        front_matter["tweet_author_name"] = target_parts.author_name
    if target_parts.is_article:
        front_matter["tweet_content_type"] = "article"
    if parent_contexts:
        front_matter["tweet_reply_to_url"] = parent_contexts[-1].url
        front_matter["tweet_reply_context_included"] = any(
            context.parts is not None for context in parent_contexts
        )
        front_matter["tweet_conversation_count"] = total_tweets
    front_matter.update(_link_card_metadata(target_parts.link_card))

    md_lines = [*front_matter_block(front_matter).splitlines(), f"# {title}"]
    if target_parts.avatar_url:
        md_lines.extend(["", f"![avatar]({target_parts.avatar_url})"])

    for parent_context in parent_contexts:
        md_lines.extend(["", "---", f"[View on X]({parent_context.url})"])
        if parent_context.parts is not None:
            md_lines.extend(["", f"**{_author_label_from_parts(parent_context.parts)}**"])
            _append_tweet_content_lines(md_lines, parent_context.parts, strip_author=True)
            _append_link_card_lines(md_lines, parent_context.parts.link_card)

    for section_url, parts in thread_parts:
        link_url = section_url or tweet_url
        md_lines.extend(["", "---", f"[View on X]({link_url})"])
        _append_tweet_content_lines(md_lines, parts, strip_author=True)
        _append_link_card_lines(md_lines, parts.link_card)

    markdown = "\n".join(md_lines).strip() + "\n"
    extra_metadata = {"tweet_id": _status_id_from_url(tweet_url) or ""}
    if target_parts.is_article:
        extra_metadata["docflow_post_url"] = tweet_url
    extra_metadata.update(_link_card_metadata(target_parts.link_card))

    return enrich_markdown_metadata(
        markdown,
        source_url=tweet_url,
        title=title,
        extra=extra_metadata,
    )


def fetch_tweet_thread_markdown(
    url: str,
    *,
    headless: bool | None = None,
    storage_state: Path | None = None,
    context_author_handle: str | None = None,
    context_time_text: str | None = None,
    context_time_datetime: str | None = None,
    capture_source: str = "liked",
    posted_kind: str | None = None,
    reply_parent_url: str | None = None,
) -> tuple[str, str]:
    """Return (markdown, filename) for a tweet, expanding threads when possible."""
    if sync_playwright is None:
        raise RuntimeError(
            "playwright is not installed. Run 'pip install playwright' and "
            "'playwright install chromium' to use this tool."
        )
    normalized_capture_source = _normalize_capture_source(capture_source)
    normalized_posted_kind = (
        _normalize_posted_kind(posted_kind) if normalized_capture_source == "posted" else None
    )
    with sync_playwright() as playwright:
        state_path = _resolve_storage_state(storage_state)
        # Authenticated detail pages currently require a desktop Chromium window.
        if headless is None:
            headless = state_path is None
        browser = playwright.chromium.launch(headless=headless)
        context_kwargs = {"user_agent": USER_AGENT, "locale": "en-US"}
        if state_path:
            context_kwargs["storage_state"] = str(state_path)
        try:
            context = browser.new_context(**context_kwargs)
        except (OSError, ValueError):
            if state_path is not None:
                raise XAuthenticationError("The saved X session could not be read.") from None
            raise
        if state_path:
            context.add_init_script(STEALTH_SNIPPET)
        page = context.new_page()
        quoted_status = _attach_quoted_status_listener(page)
        tweet_detail = _attach_tweet_detail_listener(page)
        document = _navigate_to_tweet(page, url)
        _wait_with_log(page, WAIT_MS, "load the tweet")
        _raise_if_access_issue(page)

        article = _locate_tweet_article(page, url)
        if article is None:
            _raise_if_access_issue(page)
            raise RuntimeError(
                "Could not find the post <article>. "
                "It may require login or be unavailable."
            )

        thread_payload = _read_tweet_detail(page, tweet_detail, document, url)
        target_id = _status_id_from_url(url)
        target_result = _find_tweet_result_by_rest_id(thread_payload, target_id)
        quoted_id = _find_quoted_status_id(target_result) if target_result else quoted_status["id"]
        target_parts = _extract_tweet_parts(article, url, page=page, quoted_status_id=quoted_id)
        target_time_text, target_time_datetime = _extract_time_details(article, url)
        effective_author_handle, effective_time_text, effective_time_datetime = _resolve_thread_context(
            context_author_handle,
            context_time_text,
            context_time_datetime,
            target_parts.author_handle,
            target_time_text,
            target_time_datetime,
        )
        filename = _build_filename(
            url,
            target_parts.author_handle,
            capture_source=normalized_capture_source,
        )

        parent_url = reply_parent_url or _reply_parent_url_from_payload(thread_payload, url)
        if _should_download_reply_chain(
            capture_source=normalized_capture_source,
            posted_kind=normalized_posted_kind,
            parent_url=parent_url,
            target_author_handle=target_parts.author_handle,
        ):
            parent_contexts = _extract_reply_parent_chain(
                page,
                tweet_url=url,
                first_parent_url=parent_url,
                first_payload=thread_payload,
            )
            browser.close()
            return _build_single_tweet_markdown(
                target_parts,
                url,
                capture_source=normalized_capture_source,
                posted_kind=normalized_posted_kind,
                reply_parent_contexts=parent_contexts,
                reply_parent_url=parent_url,
            ), filename

        if not effective_author_handle or not (effective_time_text or effective_time_datetime):
            browser.close()
            return _build_single_tweet_markdown(
                target_parts,
                url,
                capture_source=normalized_capture_source,
                posted_kind=normalized_posted_kind,
            ), filename

        thread_marker = _has_thread_marker(article)
        ancestors = _same_author_ancestor_ids(thread_payload, target_id, effective_author_handle)
        thread_ids = ancestors or _extract_thread_ids_from_payload(
            thread_payload,
            author_handle=effective_author_handle,
            anchor_time_datetime=effective_time_datetime,
        )

        articles = page.locator("article")
        total = articles.count()
        if total <= 1 and (not thread_ids or len(thread_ids) <= 1):
            if thread_payload is None and thread_marker:
                _wait_with_log(page, WAIT_MS, "load the thread")
                thread_payload = tweet_detail.get("payload")
                thread_ids = _extract_thread_ids_from_payload(
                    thread_payload,
                    author_handle=effective_author_handle,
                    anchor_time_datetime=effective_time_datetime,
                )
                articles = page.locator("article")
                total = articles.count()
            if total <= 1 and (not thread_ids or len(thread_ids) <= 1):
                browser.close()
                return _build_single_tweet_markdown(
                    target_parts,
                    url,
                    capture_source=normalized_capture_source,
                    posted_kind=normalized_posted_kind,
                ), filename

        target_idx = None
        if target_id:
            target_idx = article.evaluate(
                "(target) => [...document.querySelectorAll('article')].indexOf(target)"
            )

        entries: List[tuple[str | None, str | None, str | None]] = []
        for idx in range(total):
            article_handle = articles.nth(idx)
            _, author_handle = _extract_author_details(article_handle)
            article_url = url if idx == target_idx else _extract_article_status_url(article_handle, author_handle)
            time_text, time_datetime = _extract_time_details(article_handle, article_url)
            entries.append((author_handle, time_text, time_datetime))

        selected_indices = _select_thread_indices(
            entries,
            target_idx,
            author_handle=effective_author_handle,
            time_text=effective_time_text,
            anchor_time_datetime=effective_time_datetime,
        )

        if thread_ids and target_id and target_id in thread_ids:
            target_idx = thread_ids.index(target_id)
        if len(thread_ids) > 1:
            primary_handle = effective_author_handle
            handle_slug = (primary_handle or "").lstrip("@")
            thread_parts: List[tuple[str | None, TweetParts]] = []
            for rest_id in thread_ids:
                section_url = (
                    f"https://x.com/{handle_slug}/status/{rest_id}"
                    if handle_slug
                    else f"https://x.com/i/web/status/{rest_id}"
                )
                if target_id and rest_id == target_id:
                    thread_parts.append((section_url, target_parts))
                    continue
                _navigate_to_tweet(page, section_url)
                _wait_with_log(page, WAIT_MS, "load a tweet from the thread")
                art = _locate_tweet_article(page, section_url)
                if art is None:
                    _raise_if_access_issue(page)
                    if ancestors:
                        raise RuntimeError(f"Could not load the thread tweet {rest_id}.")
                    continue
                parts = _extract_tweet_parts(art, section_url, page=page)
                thread_parts.append((section_url, parts))
        else:
            if len(selected_indices) <= 1:
                browser.close()
                return _build_single_tweet_markdown(
                    target_parts,
                    url,
                    capture_source=normalized_capture_source,
                    posted_kind=normalized_posted_kind,
                ), filename

            primary_handle = effective_author_handle
            thread_parts = []
            for idx in selected_indices:
                art = articles.nth(idx)
                section_url = url if idx == target_idx else _extract_article_status_url(art, primary_handle)
                extract_url = section_url or url
                parts = target_parts if idx == target_idx else _extract_tweet_parts(art, extract_url, page=page)
                thread_parts.append((section_url, parts))

        if thread_ids and len(thread_ids) == len(thread_parts):
            handle_slug = (effective_author_handle or "").lstrip("@")
            thread_parts = [
                (
                    f"https://x.com/{handle_slug}/status/{rest_id}"
                    if handle_slug
                    else f"https://x.com/i/web/status/{rest_id}",
                    parts,
                )
                for rest_id, (_, parts) in zip(thread_ids, thread_parts)
            ]

        if len(thread_parts) <= 1:
            browser.close()
            return _build_single_tweet_markdown(
                target_parts,
                url,
                capture_source=normalized_capture_source,
                posted_kind=normalized_posted_kind,
            ), filename

        parent_contexts: List[ReplyParentContext] = []
        if normalized_capture_source == "liked":
            handle_slug = (effective_author_handle or "").lstrip("@")
            thread_root_url = thread_parts[0][0]
            if thread_ids and handle_slug:
                thread_root_url = f"https://x.com/{handle_slug}/status/{thread_ids[0]}"
            if thread_root_url:
                thread_root_parent_url = _reply_parent_url_from_payload(
                    thread_payload,
                    thread_root_url,
                )
                if _should_download_reply_chain(
                    capture_source=normalized_capture_source,
                    posted_kind=normalized_posted_kind,
                    parent_url=thread_root_parent_url,
                    target_author_handle=effective_author_handle,
                ):
                    parent_contexts = _extract_reply_parent_chain(
                        page,
                        tweet_url=thread_root_url,
                        first_parent_url=thread_root_parent_url,
                        first_payload=thread_payload,
                    )

        total_tweets = len(parent_contexts) + len(thread_parts)
        print(f"🧵 Thread downloaded ({total_tweets} tweets).")
        markdown = _build_thread_markdown(
            thread_parts,
            url,
            target_parts,
            author_handle=effective_author_handle,
            capture_source=normalized_capture_source,
            posted_kind=normalized_posted_kind,
            reply_parent_contexts=parent_contexts,
        )
        browser.close()
        return markdown, filename


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download a public tweet and save it as pipeline-ready Markdown.",
    )
    parser.add_argument("url", help="Tweet URL on https://x.com/...")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=cfg.INCOMING,
        help=f"Directory to save the Markdown (default: {cfg.INCOMING})",
    )
    parser.add_argument(
        "--filename",
        help="Filename to use (overrides the auto-generated one).",
    )
    parser.add_argument(
        "--capture-source",
        choices=sorted(VALID_CAPTURE_SOURCES),
        default="liked",
        help="Mark the downloaded Markdown as liked or posted (default: liked).",
    )
    headless_group = parser.add_mutually_exclusive_group()
    headless_group.add_argument(
        "--headless",
        dest="headless",
        action="store_true",
        default=None,
        help="Run Chromium without a window (default for anonymous captures).",
    )
    headless_group.add_argument(
        "--no-headless",
        dest="headless",
        action="store_false",
        help="Open Chromium with a window (default for authenticated captures).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output_dir: Path = args.output_dir.expanduser()
    output_dir.mkdir(parents=True, exist_ok=True)
    storage_state = cfg.TWEET_LIKES_STATE if cfg.TWEET_LIKES_STATE.exists() else None

    try:
        markdown, auto_filename = fetch_tweet_thread_markdown(
            args.url,
            headless=args.headless,
            storage_state=storage_state,
            capture_source=args.capture_source,
        )
    except PlaywrightTimeoutError as exc:
        raise SystemExit(f"❌ Timeout loading the tweet: {exc}") from exc
    except Exception as exc:  # pragma: no cover - controlled CLI output
        raise SystemExit(f"❌ Error extracting the tweet: {exc}") from exc

    filename = args.filename or auto_filename
    destination = output_dir / filename
    destination.write_text(markdown, encoding="utf-8")
    print(f"🐦 Tweet saved to {destination}")


if __name__ == "__main__":
    main()
