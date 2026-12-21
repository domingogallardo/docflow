#!/usr/bin/env python3
"""
DocumentProcessor - main class for document processing.
"""
import json
from pathlib import Path
from typing import Callable, Iterable, List, NamedTuple, Optional, Sequence, Tuple
from datetime import datetime
from urllib.parse import urlparse

import requests
from openai import APIError

import utils as U
import config as cfg
from pdf_processor import PDFProcessor
from podcast_processor import PodcastProcessor
from image_processor import ImageProcessor
from markdown_processor import MarkdownProcessor
from path_utils import unique_path
from web_clipper_wrapper import (
    URL_RE,
    download_url_to_markdown,
    read_urls_from_file,
)
from utils.tweet_to_markdown import XAuthenticationError, fetch_tweet_thread_markdown
from utils.x_likes_fetcher import (
    LikeTweet,
    fetch_like_items_with_state,
    fetch_post_items_with_state,
    fetch_reply_items_with_state,
)
from utils.weekly_tweet_consolidation import weekly_status_id, weekly_tweet_weeks

PIPELINE_STEPS = (
    ("tweets", "process_tweets_pipeline"),
    ("urls", "process_web_urls"),
    ("podcasts", "process_podcasts"),
    ("pdfs", "process_pdfs"),
    ("images", "process_images"),
    ("md", "process_markdown"),
)
TARGET_HANDLERS = dict(PIPELINE_STEPS)
PIPELINE_TARGETS = tuple(name for name, _ in PIPELINE_STEPS)


class TweetArticleSource(NamedTuple):
    tweet_url: str
    week: str = ""


class DocumentProcessor:
    """Main document processor with modular, configurable logic."""
    
    def __init__(self, base_dir: Path, year: int):
        self.base_dir = Path(base_dir)
        self.year = year
        self.incoming = self.base_dir / "Incoming"
        self.posts_dest = self._year_dir("Posts")
        self.pdfs_dest = self._year_dir("Pdfs")
        self.podcasts_dest = self._year_dir("Podcasts")
        self.images_dest = self._year_dir("Images")
        self.tweets_dest = self._year_dir("Tweets")
        self.processed_history = self.incoming / "processed_history.txt"
        self.tweets_processed = self.incoming / "tweets_processed.txt"
        self.tweets_failed = self.incoming / "tweets_failed.txt"
        self.tweets_posted_processed = self.incoming / "tweets_posted_processed.txt"
        self.tweets_posted_failed = self.incoming / "tweets_posted_failed.txt"
        self.tweets_replies_processed = self.incoming / "tweets_replies_processed.txt"
        self.tweets_replies_failed = self.incoming / "tweets_replies_failed.txt"
        self.links_file = self.incoming / "links.txt"
        self.links_failed = self.incoming / "links_failed.txt"
        self.tweet_article_sources = self.incoming / "tweet_article_sources.json"

        self.pdf_processor = PDFProcessor(self.incoming, self.pdfs_dest)
        self.podcast_processor = PodcastProcessor(self.incoming, self.podcasts_dest)
        self.image_processor = ImageProcessor(self.incoming, self.images_dest)
        self.markdown_processor = MarkdownProcessor(
            self.incoming,
            self.posts_dest,
            podcast_destination_dir=self.podcasts_dest,
        )
        self.tweet_processor = MarkdownProcessor(self.incoming, self.tweets_dest)
        self._history: List[Path] = []

    def _year_dir(self, kind: str) -> Path:
        """Build the yearly path for the given kind."""
        return self.base_dir / kind / f"{kind} {self.year}"

    def _run_and_remember(self, fn: Callable[[], List[Path]]) -> List[Path]:
        """Run a processing function and record its results."""
        paths = fn()
        self._remember(paths)
        return paths

    def process_tweet_urls(self, *, retry_only: bool = False) -> List[Path]:
        """Fetch recent likes/posts from X and generate Markdown in Incoming/."""
        generated = self._process_tweet_source(
            capture_source="liked",
            timeline_label="your likes",
            processed_path=self.tweets_processed,
            failed_path=self.tweets_failed,
            max_setting_name="TWEET_LIKES_MAX",
            fetch_items=None if retry_only else self._fetch_like_items,
        )
        if cfg.TWEET_POSTS_URL and not retry_only:
            generated = self._merge_paths(
                generated,
                self._process_tweet_source(
                    capture_source="posted",
                    timeline_label="your posted tweets/reposts",
                    processed_path=self.tweets_posted_processed,
                    failed_path=self.tweets_posted_failed,
                    max_setting_name="TWEET_POSTS_MAX",
                    fetch_items=self._fetch_post_items,
                    default_posted_kind="post",
                ),
            )
            generated = self._merge_paths(
                generated,
                self._process_tweet_source(
                    capture_source="posted",
                    timeline_label="your replies",
                    processed_path=self.tweets_replies_processed,
                    failed_path=self.tweets_replies_failed,
                    max_setting_name="TWEET_REPLIES_MAX",
                    fetch_items=self._fetch_reply_items,
                    default_posted_kind="reply",
                    skip_processed_paths=(self.tweets_posted_processed,),
                ),
            )
        return generated

    def _process_tweet_source(
        self,
        *,
        capture_source: str,
        timeline_label: str,
        processed_path: Path,
        failed_path: Path,
        max_setting_name: str,
        fetch_items: Callable[..., Tuple[List[LikeTweet], bool, int]] | None,
        default_posted_kind: str | None = None,
        skip_processed_paths: Sequence[Path] = (),
    ) -> List[Path]:
        failed_urls = self._load_failed_urls(failed_path=failed_path)
        processed_urls = self._load_processed_urls(processed_path=processed_path)
        skip_processed_set = {
            url
            for skip_path in skip_processed_paths
            for url in self._load_processed_urls(processed_path=skip_path)
        }
        processed_set = set(processed_urls) | skip_processed_set
        pending_failed = {url: None for url in failed_urls if url not in processed_set}
        fetch_error = False
        stop_found = False
        total_articles = 0
        last_processed = self._last_processed_tweet_url(processed_path=processed_path)

        items = []
        if fetch_items is not None:
            try:
                items, stop_found, total_articles = fetch_items(last_processed=last_processed)
            except Exception as exc:
                print(f"🐦 Could not read X {timeline_label}: {exc}")
                fetch_error = True

        if items and last_processed and not stop_found:
            anchor_url = self._first_processed_like_url(items, processed_set)
            if anchor_url:
                processed_urls = self._promote_processed_url(
                    processed_urls,
                    anchor_url,
                    processed_path=processed_path,
                )
                processed_set = set(processed_urls) | skip_processed_set
            else:
                print(
                    "⚠️  Last processed URL not found in "
                    f"{timeline_label}; check the {max_setting_name} limit "
                    f"(visible articles: {total_articles})."
                )

        if not items and not pending_failed:
            self._write_failed_urls(list(pending_failed.keys()), failed_path=failed_path)
            if not fetch_error:
                print(f"🐦 No new tweets found in {timeline_label}")
            return []

        fresh_items = [item for item in items if item.url not in processed_set]
        fresh_url_set = {item.url for item in fresh_items}
        retry_urls = [url for url in pending_failed if url not in fresh_url_set]

        if not fresh_items and not retry_urls:
            self._write_failed_urls(list(pending_failed.keys()), failed_path=failed_path)
            print(f"🐦 No new {capture_source} tweets pending (everything is already processed).")
            return []

        if retry_urls:
            print(f"🐦 Retrying {len(retry_urls)} failed {capture_source} tweet(s).")

        generated: List[Path] = []
        written_fresh_urls: List[str] = []
        written_retry_urls: List[str] = []
        queue: List[LikeTweet] = list(fresh_items) + [
            LikeTweet(url=url, posted_kind=default_posted_kind) for url in retry_urls
        ]
        weekly_tweets = weekly_tweet_weeks(self.base_dir) if capture_source == "liked" else {}
        auth_error = None

        for index, item in enumerate(queue):
            posted_kind = item.posted_kind or default_posted_kind
            try:
                markdown, filename = fetch_tweet_thread_markdown(
                    item.url,
                    # Use storage_state to avoid X's login wall.
                    storage_state=cfg.TWEET_LIKES_STATE,
                    context_author_handle=item.author_handle,
                    context_time_text=item.time_text,
                    context_time_datetime=item.time_datetime,
                    capture_source=capture_source,
                    posted_kind=posted_kind,
                    reply_parent_url=item.reply_to_url,
                )
            except XAuthenticationError as exc:
                print(f"❌ Error processing {item.url}: {exc}")
                for pending in queue[index:]:
                    pending_failed.setdefault(pending.url, None)
                auth_error = exc
                break
            except Exception as exc:
                print(f"❌ Error processing {item.url}: {exc}")
                pending_failed.setdefault(item.url, None)
                continue

            destination = self._unique_destination(self.incoming / filename)
            week = weekly_tweets.get(weekly_status_id(item.url), "")
            if week:
                meta, _ = U.split_front_matter(markdown)
                if meta.get("tweet_content_type", "").strip().lower() == "article":
                    markdown = U.upsert_front_matter(markdown, {"tweet_weekly_week": week})
            destination.write_text(markdown, encoding="utf-8")
            generated.append(destination)
            article_sources = self._extract_primary_article_links_with_sources_from_tweet_markdown(
                markdown,
                resolve_short_url=self._resolve_tco_url,
            )
            article_links = [url for url, _ in article_sources]
            queued_links = self._append_links_to_queue(article_links, links_path=self.links_file)
            source_links = read_urls_from_file(self.links_file) if week and article_links else queued_links
            self._record_tweet_article_sources(
                article_sources,
                source_links,
                sources_path=self.tweet_article_sources,
                week=week,
            )
            if queued_links:
                print(f"🔗 Queued {len(queued_links)} article link(s) from tweet")
            if item.url in fresh_url_set:
                written_fresh_urls.append(item.url)
            else:
                written_retry_urls.append(item.url)
            pending_failed.pop(item.url, None)
            print(f"🐦 Tweet saved as {destination.name}")

        if written_fresh_urls or written_retry_urls:
            self._record_processed_urls(
                fresh_urls=written_fresh_urls,
                retry_urls=written_retry_urls,
                processed_path=processed_path,
            )
        self._write_failed_urls(list(pending_failed.keys()), failed_path=failed_path)

        if auth_error is not None:
            raise auth_error
        return generated

    def _unique_destination(self, target: Path) -> Path:
        """Generate a unique name to avoid overwriting existing files."""
        return unique_path(target)

    def _fetch_like_items(
        self,
        *,
        last_processed: str | None,
    ) -> Tuple[List[LikeTweet], bool, int]:
        if not cfg.TWEET_LIKES_STATE:
            raise RuntimeError("Configure TWEET_LIKES_STATE with the storage_state exported from X.")
        items, stop_found, total_articles = fetch_like_items_with_state(
            cfg.TWEET_LIKES_STATE,
            likes_url=cfg.TWEET_LIKES_URL,
            max_tweets=cfg.TWEET_LIKES_MAX,
            stop_at_url=last_processed,
            headless=False,
        )
        return items, stop_found, total_articles

    def _fetch_post_items(
        self,
        *,
        last_processed: str | None,
    ) -> Tuple[List[LikeTweet], bool, int]:
        if not cfg.TWEET_LIKES_STATE:
            raise RuntimeError("Configure TWEET_LIKES_STATE with the storage_state exported from X.")
        if not cfg.TWEET_POSTS_URL:
            return [], False, 0
        items, stop_found, total_articles = fetch_post_items_with_state(
            cfg.TWEET_LIKES_STATE,
            posts_url=cfg.TWEET_POSTS_URL,
            max_tweets=cfg.TWEET_POSTS_MAX,
            stop_at_url=last_processed,
            headless=False,
        )
        return items, stop_found, total_articles

    def _fetch_reply_items(
        self,
        *,
        last_processed: str | None,
    ) -> Tuple[List[LikeTweet], bool, int]:
        if not cfg.TWEET_LIKES_STATE:
            raise RuntimeError("Configure TWEET_LIKES_STATE with the storage_state exported from X.")
        if not cfg.TWEET_POSTS_URL:
            return [], False, 0
        replies_url = cfg.TWEET_REPLIES_URL or cfg.TWEET_POSTS_URL.rstrip("/") + "/with_replies"
        items, stop_found, total_articles = fetch_reply_items_with_state(
            cfg.TWEET_LIKES_STATE,
            replies_url=replies_url,
            max_tweets=cfg.TWEET_REPLIES_MAX,
            stop_at_url=last_processed,
            headless=False,
        )
        return items, stop_found, total_articles

    def _last_processed_tweet_url(self, *, processed_path: Path | None = None) -> Optional[str]:
        lines = self._load_processed_urls(processed_path=processed_path)
        if not lines:
            return None
        return lines[0]

    @staticmethod
    def _load_url_file(path: Path) -> List[str]:
        if not path.exists():
            return []
        lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
        return [line for line in lines if line]

    def _load_processed_urls(self, *, processed_path: Path | None = None) -> List[str]:
        return self._load_url_file(processed_path or self.tweets_processed)

    def _load_failed_urls(self, *, failed_path: Path | None = None) -> List[str]:
        return self._load_url_file(failed_path or self.tweets_failed)

    @staticmethod
    def _write_url_file(path: Path, urls: List[str]) -> None:
        if not urls:
            if path.exists():
                path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(urls) + "\n", encoding="utf-8")

    def _write_failed_urls(self, urls: List[str], *, failed_path: Path | None = None) -> None:
        self._write_url_file(failed_path or self.tweets_failed, urls)

    def _write_processed_urls(self, urls: List[str], *, processed_path: Path | None = None) -> None:
        self._write_url_file(processed_path or self.tweets_processed, urls)

    @staticmethod
    def _append_url_history(urls: Sequence[str], *, history_path: Path) -> None:
        if not urls:
            return
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines_new = [f"{url} - {timestamp}\n" for url in urls]
        old_content = history_path.read_text(encoding="utf-8") if history_path.exists() else ""
        history_path.parent.mkdir(parents=True, exist_ok=True)
        history_path.write_text("".join(lines_new) + old_content, encoding="utf-8")

    @staticmethod
    def _clear_recovered_link_failures(urls: Sequence[str], *, failed_path: Path) -> None:
        """Remove old failures for URLs whose latest download succeeded."""
        if not urls or not failed_path.exists():
            return
        recovered = set(urls)
        lines = failed_path.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = []
        for line in lines:
            fields = line.split("\t", 2)
            if len(fields) >= 2 and fields[1].strip() in recovered:
                continue
            kept.append(line)
        if kept != lines:
            failed_path.write_text("".join(kept), encoding="utf-8")

    @staticmethod
    def _append_link_failures(failures: Sequence[Tuple[str, str]], *, failed_path: Path) -> None:
        if not failures:
            return
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        failed_path.parent.mkdir(parents=True, exist_ok=True)
        with failed_path.open("a", encoding="utf-8") as fh:
            for url, reason in failures:
                clean_reason = " ".join(str(reason).replace("\t", " ").split())
                fh.write(f"{timestamp}\t{url}\t{clean_reason}\n")

    @staticmethod
    def _is_tweet_article_url(url: str) -> bool:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        ignored_hosts = {
            "x.com",
            "twitter.com",
            "mobile.twitter.com",
            "t.co",
            "pic.x.com",
        }
        if host in ignored_hosts:
            return False
        if host.endswith(".twimg.com"):
            return False
        path = parsed.path.lower()
        if path.endswith(".pdf"):
            return False
        return not (host == "arxiv.org" and path.startswith("/pdf/"))

    @staticmethod
    def _is_tco_url(url: str) -> bool:
        host = (urlparse(url).hostname or "").lower()
        return host == "t.co" or host.endswith(".t.co")

    @staticmethod
    def _resolve_tco_url(url: str, *, timeout: int = 15) -> str | None:
        if not DocumentProcessor._is_tco_url(url):
            return None
        headers = {"User-Agent": "Mozilla/5.0"}
        for method in (requests.head, requests.get):
            try:
                response = method(url, allow_redirects=True, timeout=timeout, headers=headers)
                response.raise_for_status()
            except requests.RequestException:
                continue
            if response.url and response.url != url:
                return response.url
        return None

    @classmethod
    def _extract_primary_article_links_with_sources_from_tweet_markdown(
        cls,
        markdown: str,
        *,
        resolve_short_url: Callable[[str], str | None] | None = None,
    ) -> List[Tuple[str, str]]:
        """Return article links with the X post URL whose block exposed them."""
        links: List[str] = []
        links_with_sources: List[Tuple[str, str]] = []
        current_block: List[str] = []
        current_source = ""

        def flush_block() -> None:
            if not current_block:
                return
            link = cls._first_article_link_in_tweet_block(
                current_block,
                resolve_short_url=resolve_short_url,
            )
            if link:
                links.append(link)
                links_with_sources.append((link, current_source))
            current_block.clear()

        for line in markdown.splitlines():
            if line.startswith("[View on X]("):
                flush_block()
                current_block.append(line)
                match = URL_RE.search(line)
                current_source = match.group(0).rstrip(").,;") if match else ""
                continue
            if line.strip() == "---":
                flush_block()
                current_source = ""
                continue
            if current_block:
                current_block.append(line)

        flush_block()
        deduped_links = cls._dedupe_urls(links)
        sources_by_link = dict(links_with_sources)
        return [(link, sources_by_link.get(link, "")) for link in deduped_links]

    @classmethod
    def _first_article_link_in_tweet_block(
        cls,
        lines: Sequence[str],
        *,
        resolve_short_url: Callable[[str], str | None] | None = None,
    ) -> str | None:
        short_urls: List[str] = []
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("[View quoted tweet](") or stripped == "Quote":
                return None
            if stripped.startswith(("![", "[![")):
                continue
            for match in URL_RE.finditer(line):
                url = match.group(0).rstrip(").,;:!\u2026")
                if cls._is_tweet_article_url(url):
                    return url
                if resolve_short_url and cls._is_tco_url(url):
                    short_urls.append(url)
        for short_url in short_urls:
            resolved_url = resolve_short_url(short_url)
            if resolved_url and cls._is_tweet_article_url(resolved_url):
                return resolved_url
        return None

    def _append_links_to_queue(self, urls: Sequence[str], *, links_path: Path) -> List[str]:
        """Append new URLs to links.txt without duplicating queued or processed URLs."""
        candidates = self._dedupe_urls(urls)
        if not candidates:
            return []

        existing_queued = set(read_urls_from_file(links_path))
        processed_history = (
            self.processed_history.read_text(encoding="utf-8", errors="replace")
            if self.processed_history.exists()
            else ""
        )
        new_urls = [
            url
            for url in candidates
            if url not in existing_queued and url not in processed_history
        ]
        if not new_urls:
            return []

        links_path.parent.mkdir(parents=True, exist_ok=True)
        prefix = ""
        if links_path.exists():
            current = links_path.read_text(encoding="utf-8", errors="replace")
            if current:
                prefix = "" if current.endswith("\n") else "\n"
        with links_path.open("a", encoding="utf-8") as fh:
            if prefix:
                fh.write(prefix)
            for url in new_urls:
                fh.write(f"{url}\n")
        return new_urls

    @staticmethod
    def _load_tweet_article_sources(path: Path) -> dict[str, TweetArticleSource]:
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        if not isinstance(raw, dict):
            return {}
        sources = {}
        for url, source in raw.items():
            if not url.startswith(("http://", "https://")):
                continue
            tweet_url = source.get("tweet_url") if isinstance(source, dict) else source
            week = source.get("week", "") if isinstance(source, dict) else ""
            if isinstance(tweet_url, str) and tweet_url.startswith(("http://", "https://")):
                sources[url] = TweetArticleSource(tweet_url, week if isinstance(week, str) else "")
        return sources

    @staticmethod
    def _write_tweet_article_sources(path: Path, sources: dict[str, TweetArticleSource]) -> None:
        if not sources:
            if path.exists():
                path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            url: source._asdict() if source.week else source.tweet_url
            for url, source in sources.items()
        }
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)

    @classmethod
    def _record_tweet_article_sources(
        cls,
        article_sources: Sequence[Tuple[str, str]],
        queued_links: Sequence[str],
        *,
        sources_path: Path,
        week: str = "",
    ) -> None:
        queued = set(queued_links)
        if not queued:
            return
        sources = cls._load_tweet_article_sources(sources_path)
        changed = False
        for article_url, tweet_url in article_sources:
            if article_url not in queued or not tweet_url:
                continue
            previous = sources.get(article_url)
            source = TweetArticleSource(tweet_url, week)
            if previous == source or (previous and previous.week and not week):
                continue
            sources[article_url] = source
            changed = True
        if changed:
            cls._write_tweet_article_sources(sources_path, sources)

    @classmethod
    def _remove_tweet_article_sources(
        cls,
        urls: Sequence[str],
        *,
        sources_path: Path,
    ) -> None:
        if not urls or not sources_path.exists():
            return
        sources = cls._load_tweet_article_sources(sources_path)
        if not sources:
            return
        remove = set(urls)
        updated = {url: source for url, source in sources.items() if url not in remove}
        if len(updated) != len(sources):
            cls._write_tweet_article_sources(sources_path, updated)

    @staticmethod
    def _remove_urls_from_links_file(path: Path, processed_urls: Sequence[str]) -> None:
        if not processed_urls or not path.exists():
            return

        processed_set = set(processed_urls)
        kept_lines: List[str] = []
        changed = False
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            found_urls = {match.group(0).rstrip(").,;") for match in URL_RE.finditer(line)}
            if found_urls & processed_set:
                changed = True
                continue
            kept_lines.append(line)

        if changed:
            new_content = "\n".join(kept_lines)
            if new_content:
                new_content += "\n"
            path.write_text(new_content, encoding="utf-8")

    @staticmethod
    def _dedupe_urls(urls: Sequence[str]) -> List[str]:
        seen: set[str] = set()
        ordered: List[str] = []
        for url in urls:
            if not url or url in seen:
                continue
            seen.add(url)
            ordered.append(url)
        return ordered

    def _record_processed_urls(
        self,
        *,
        fresh_urls: List[str],
        retry_urls: List[str],
        processed_path: Path | None = None,
    ) -> None:
        fresh = self._dedupe_urls(fresh_urls)
        retries = self._dedupe_urls(retry_urls)
        if not fresh and not retries:
            return

        existing = self._load_processed_urls(processed_path=processed_path)
        fresh_set = set(fresh)
        retry_set = set(retries)
        middle = [url for url in existing if url not in fresh_set and url not in retry_set]
        ordered = [*fresh, *middle, *retries]
        self._write_processed_urls(ordered, processed_path=processed_path)

    def _promote_processed_url(
        self,
        processed_urls: Sequence[str],
        anchor_url: str,
        *,
        processed_path: Path | None = None,
    ) -> List[str]:
        if not processed_urls:
            return []
        if processed_urls[0] == anchor_url:
            return list(processed_urls)
        if anchor_url not in processed_urls:
            return list(processed_urls)

        reordered = [anchor_url, *[url for url in processed_urls if url != anchor_url]]
        self._write_processed_urls(reordered, processed_path=processed_path)
        return reordered

    @staticmethod
    def _first_processed_like_url(likes: Sequence[LikeTweet], processed_set: set[str]) -> str | None:
        for like in likes:
            if like.url in processed_set:
                return like.url
        return None

    def process_podcasts(self) -> List[Path]:
        """Process podcast files with the unified processor."""
        # Use the unified processor for the whole podcasts pipeline.
        return self._run_and_remember(self.podcast_processor.process_podcasts)

    def process_pdfs(self) -> List[Path]:
        """Process PDFs using the specialized processor."""
        return self._run_and_remember(self.pdf_processor.process_pdfs)
    
    def process_images(self) -> List[Path]:
        """Process images by moving them and generating the yearly gallery."""
        return self._run_and_remember(self.image_processor.process_images)

    def process_markdown(self, inputs: Iterable[Path] | None = None) -> List[Path]:
        """Process generic Markdown files."""
        process = self.markdown_processor.process_markdown
        paths = self._run_and_remember(process if inputs is None else lambda: process(inputs))
        if self.year == 2026:
            from utils.classify_post_topics_2026 import classify_ingested_posts

            try:
                classify_ingested_posts(self.base_dir, paths, cfg.OPENAI_KEY)
            except (APIError, OSError, ValueError) as exc:
                print(f"⚠️ Post topic classification could not finish ({type(exc).__name__}).")
        return paths

    def _saved_web_urls(self, urls: Sequence[str]) -> set[str]:
        """Find redirected URLs with a staged clip or an archived post pair."""
        history_urls = set(read_urls_from_file(self.processed_history))
        archived_candidates = history_urls.intersection(urls)
        pending_candidates = set(urls)
        saved: set[str] = set()
        for path in self.incoming.glob("clipper-*.md"):
            original = self._clip_original_url(path)
            if original in pending_candidates:
                saved.add(original)

        archived_candidates.difference_update(saved)
        if archived_candidates:
            for path in sorted((self.base_dir / "Posts").glob("Posts *"), reverse=True):
                for post in path.glob("*.md"):
                    original = self._clip_original_url(post)
                    if original in archived_candidates and post.with_suffix(".html").is_file():
                        saved.add(original)
                        archived_candidates.remove(original)
                        if not archived_candidates:
                            return saved
        return saved

    @staticmethod
    def _clip_original_url(path: Path) -> str:
        try:
            with path.open(encoding="utf-8") as stream:
                first_line = stream.readline()
                if first_line.strip() != "---":
                    return ""
                header = [first_line]
                for line in stream:
                    header.append(line)
                    if line.strip() == "---":
                        metadata, _ = U.split_front_matter("".join(header))
                        original = metadata.get("docflow_original_url", "")
                        if original and metadata.get("docflow_final_url") and any(
                            body_line.strip() for body_line in stream
                        ):
                            return original
                        break
        except (OSError, UnicodeError):
            return ""
        return ""

    def process_web_urls(self) -> List[Path]:
        """Download the full web queue for the subsequent Markdown stage."""
        return self._download_web_urls(
            read_urls_from_file(self.links_file),
            self._load_tweet_article_sources(self.tweet_article_sources),
        )

    def process_weekly_articles(self) -> List[Path]:
        """Archive only links attributed to a weekly selection, without opening X."""
        sources = self._load_tweet_article_sources(self.tweet_article_sources)
        urls = [
            url for url in read_urls_from_file(self.links_file)
            if url in sources and sources[url].week
        ]
        articles = self._download_web_urls(urls, sources)
        return self.process_markdown(articles) if articles else []

    def _download_web_urls(
        self, urls: Sequence[str], tweet_article_sources: dict[str, TweetArticleSource],
    ) -> List[Path]:
        """Download a queue subset and retain source attribution on failure."""
        if not urls:
            print("🔗 No URLs found to download")
            return []

        generated: List[Path] = []
        processed_urls: List[str] = []
        failures: List[Tuple[str, str]] = []
        saved_urls = self._saved_web_urls(urls)

        print(f"🔗 Processing {len(urls)} web URL(s)...")
        for url in urls:
            if url in saved_urls:
                processed_urls.append(url)
                print("✅ Redirected URL already saved")
                continue

            try:
                source = tweet_article_sources.get(url)
                if source:
                    weekly_metadata = {"tweet_weekly_week": source.week} if source.week else {}
                    result = download_url_to_markdown(
                        url,
                        output_dir=self.incoming,
                        source_x_post_url=source.tweet_url,
                        **weekly_metadata,
                    )
                else:
                    result = download_url_to_markdown(url, output_dir=self.incoming)
            except Exception as exc:
                failures.append((url, str(exc)))
                print(f"❌ Error downloading {url}: {exc}")
                continue

            generated.append(result.output_path)
            processed_urls.append(url)
            print(f"✅ URL saved as Markdown: {result.output_path.name}")

        if processed_urls:
            self._append_url_history(processed_urls, history_path=self.processed_history)
            self._clear_recovered_link_failures(processed_urls, failed_path=self.links_failed)
            print(f"🔗 {len(processed_urls)} URL(s) processed")

        if failures:
            self._append_link_failures(failures, failed_path=self.links_failed)
            print(f"⚠️  {len(failures)} URL(s) failed; see {self.links_failed}")

        attempted_urls = [*processed_urls, *[url for url, _ in failures]]
        if attempted_urls:
            self._remove_urls_from_links_file(self.links_file, attempted_urls)
            self._remove_tweet_article_sources(
                processed_urls,
                sources_path=self.tweet_article_sources,
            )
            print(f"🔗 {len(attempted_urls)} attempted URL(s) removed from links.txt")

        return generated
    
    def process_tweets_pipeline(
        self, *, log_empty_conversion: bool = True, retry_only: bool = False,
    ) -> List[Path]:
        """Process the tweet queue and move results to the appropriate yearly folder."""
        generated = self.process_tweet_urls(retry_only=True) if retry_only else self.process_tweet_urls()
        tweet_markdown = self._merge_paths(self._list_tweet_markdown(), generated)
        moved = self._process_tweet_markdown_subset(tweet_markdown, log_empty=log_empty_conversion)
        from utils.weekly_tweet_consolidation import consolidate_latest_week
        complete = consolidate_latest_week(self.base_dir)
        if complete is False and not retry_only:
            # The manifest just queued selected posts missing from the timeline.
            print("Retrying missing weekly tweets from saved URLs")
            recovered = self.process_tweet_urls(retry_only=True)
            moved.extend(self._process_tweet_markdown_subset(recovered, log_empty=False))
            complete = consolidate_latest_week(self.base_dir)
        if complete is False:
            print("Warning: weekly archive incomplete. Missing tweets remain queued.")
        return moved

    def process_targets(
        self, targets: Iterable[str], *, log_empty_tweets: bool = True, retry_only: bool = False,
    ) -> bool:
        """Run a subset of the pipeline for the given targets."""
        try:
            targets = tuple(targets)
            for index, target in enumerate(targets):
                handler_name = TARGET_HANDLERS[target]
                handler = getattr(self, handler_name)
                if target == "tweets":
                    if retry_only:
                        handler(log_empty_conversion=log_empty_tweets, retry_only=True)
                    else:
                        handler(log_empty_conversion=log_empty_tweets)
                    # A later URL stage already consumes the entire queue.
                    if "urls" not in targets[index + 1:]:
                        self.process_weekly_articles()
                else:
                    handler()
            self.register_all_files()
            print("Pipeline completed ✅")
            return True
        except Exception as e:
            print(f"❌ Pipeline error: {e}")
            return False

    def _process_tweet_markdown_subset(
        self,
        markdown_files: Iterable[Path],
        *,
        log_empty: bool = True,
    ) -> List[Path]:
        files = [Path(path) for path in markdown_files if Path(path).exists()]
        if not files:
            if log_empty:
                print("🐦 No new tweets to convert to HTML")
            return []
        article_files = [
            path for path in files
            if self.tweet_processor.is_tweet_article_markdown(path)
        ]
        article_file_set = set(article_files)
        regular_files = [path for path in files if path not in article_file_set]

        moved: List[Path] = []
        if regular_files:
            moved.extend(
                self._run_and_remember(
                    lambda: self.tweet_processor.process_tweet_markdown_subset(regular_files)
                )
            )
        if article_files:
            moved.extend(
                self._run_and_remember(
                    lambda: self.markdown_processor.process_tweet_markdown_subset(article_files)
                )
            )
        return moved
    
    def register_all_files(self) -> None:
        """Register all processed files in history."""
        if self._history:
            U.register_paths(
                self._history,
                base_dir=self.base_dir,
                historial_path=self.processed_history,
            )
            self._history = []
    
    def process_all(self) -> bool:
        """Run the full pipeline."""
        return self.process_targets(PIPELINE_TARGETS, log_empty_tweets=False)

    def _remember(self, paths: List[Path]) -> None:
        self._history.extend(paths)

    @staticmethod
    def _merge_paths(primary: Iterable[Path], secondary: Iterable[Path]) -> List[Path]:
        seen: set[Path] = set()
        merged: List[Path] = []
        for path in list(primary) + list(secondary):
            path = Path(path)
            if path in seen:
                continue
            seen.add(path)
            merged.append(path)
        return merged

    def _list_tweet_markdown(self) -> List[Path]:
        return [
            path for path in self.incoming.rglob("*.md")
            if self.tweet_processor.is_tweet_markdown(path)
        ]
