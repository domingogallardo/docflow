"""Classify Browse → Posts 2026 with the OpenAI Decisions API."""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import time
from typing import cast

from bs4 import BeautifulSoup
from openai import APIError, APIStatusError, RateLimitError

from utils.build_browse_index import (
    _is_visible_file_name, _post_effective_date_epoch, _skip_directory, rebuild_browse_for_path,
)
from utils.markdown_utils import extract_markdown_title, split_front_matter
from utils.post_topics import BROWSE_THRESHOLD, STATE_NAME, catalog_questions
from utils.site_paths import library_roots, rel_path_from_abs, site_root, state_root, viewer_url_for_rel_path
from utils.site_state import _write_state, list_done, list_reading

MODEL = "gpt-6-luna"
PILOT_SIZE = 100
PILOT_SEED = 20261130
THRESHOLDS = (0.5, 0.7)


@dataclass(frozen=True)
class Article:
    path: str
    month: str
    title: str
    summary: str

    def fingerprint(self, classifier: str) -> str:
        return digest([classifier, self.title, self.summary])

    def shared_input(self) -> dict[str, str]:
        return {"title": self.title, **({"summary": self.summary} if self.summary else {})}


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def browse_articles(base_dir: Path) -> dict[str, Article]:
    root = library_roots(base_dir)["posts"] / "Posts 2026"
    if not root.is_dir():
        raise ValueError("Posts 2026 directory is missing")
    excluded = list_reading(base_dir) | list_done(base_dir)
    articles = {}
    for folder, directories, files in os.walk(root):
        directories[:] = sorted(name for name in directories if not _skip_directory(name))
        for name in sorted(files):
            if not _is_visible_file_name(name):
                continue
            path = Path(folder) / name
            relative = rel_path_from_abs(base_dir, path)
            if relative in excluded:
                continue
            articles[relative] = read_article(path, relative)
    return articles


def read_article(path: Path, relative: str) -> Article:
    try:
        markdown = path.with_suffix(".md").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        markdown = ""
    meta, _ = split_front_matter(markdown)
    title = str(meta.get("title") or "").strip() or extract_markdown_title(markdown) or path.stem
    summary = str(meta.get("docflow_summary") or "").strip()
    epoch = _post_effective_date_epoch(path)
    month = datetime.fromtimestamp(epoch).strftime("%Y-%m") if epoch is not None else "undated"
    return Article(relative, month, title, summary)


def sample_articles(articles: dict[str, Article], size: int, seed: int) -> list[str]:
    groups = defaultdict(list)
    for path in sorted(articles):
        groups[articles[path].month].append(path)
    if not len(groups) <= size <= len(articles):
        raise ValueError("Pilot size cannot cover all date groups")
    allocation = dict.fromkeys(groups, 1)
    for _ in range(size - len(groups)):
        month = max(
            (month for month in sorted(groups) if allocation[month] < len(groups[month])),
            key=lambda month: len(groups[month]) * size / len(articles) - allocation[month],
        )
        allocation[month] += 1
    rng = random.Random(seed)
    return [
        path for month in sorted(groups)
        for path in rng.sample(groups[month], allocation[month])
    ]


def validate_probabilities(response: dict, expected: set[str]) -> dict[str, float]:
    answers = response.get("answers") if isinstance(response, dict) else None
    if not isinstance(answers, list):
        raise ValueError("Decisions response is missing its answers")
    probabilities = {}
    for answer in answers:
        if not isinstance(answer, dict) or answer.get("type") != "predicate":
            raise ValueError("Decisions returned a non-predicate answer")
        name, probability = answer.get("name"), answer.get("probability")
        if not isinstance(name, str) or name not in expected or name in probabilities:
            raise ValueError("Decisions returned an unexpected or duplicate topic")
        if type(probability) not in (int, float) or not 0 <= probability <= 1:
            raise ValueError("Decisions returned an invalid probability")
        probabilities[name] = probability
    if probabilities.keys() != expected:
        raise ValueError("Decisions response is missing topics")
    return probabilities


def assignments(probabilities: dict[str, float], threshold: float) -> list[str]:
    topics = sorted(
        (name for name, probability in probabilities.items() if probability >= threshold),
        key=lambda name: (-probabilities[name], name),
    )[:3]
    if "mente_y_cerebro" in topics and "ciencia_y_espacio" in topics:
        topics.remove("ciencia_y_espacio")
    return topics


def decision_request(article: Article, questions: list[dict[str, str]]) -> dict:
    return {
        "model": MODEL,
        "input": [{"role": "user", "content": [{"type": "input_json", "data": article.shared_input()}]}],
        "questions": questions,
    }


def classify(
    articles: dict[str, Article],
    paths: list[str],
    questions: list[dict[str, str]],
    state: dict,
    state_path: Path,
    make_decision: Callable[[dict], dict],
    *,
    skip_refusals: bool = False,
    labels: dict[str, str] | None = None,
) -> None:
    classifier = digest([MODEL, questions])
    expected = {question["name"] for question in questions}
    items = state["items"]
    refusals = state.get("refusals", {})
    fingerprints = {path: articles[path].fingerprint(classifier) for path in paths}
    pending = [
        path for path in paths
        if items.get(path, {}).get("fingerprint") != fingerprints[path]
        and (not skip_refusals or refusals.get(path) != fingerprints[path])
    ]
    print(f"Selected {len(paths)} articles; {len(pending)} need classification.", flush=True)
    for index, path in enumerate(pending, 1):
        article = articles[path]
        title = " ".join(article.title.split())
        response = make_decision(decision_request(article, questions))
        try:
            probabilities = validate_probabilities(response, expected)
        except ValueError:
            answers = response.get("answers") if isinstance(response, dict) else None
            if not skip_refusals or not isinstance(answers, list) or not any(
                isinstance(answer, dict) and answer.get("type") == "refusal"
                and isinstance(answer.get("name"), str)
                and answer.get("name") in expected for answer in answers
            ):
                raise
            refusals[path] = fingerprints[path]
            state["refusals"] = refusals
            _write_state(state_path, state)
            print(f"[{index}/{len(pending)}] {title} — API refused", flush=True)
            continue
        items[path] = {
            "fingerprint": fingerprints[path],
            "probabilities": probabilities,
            "topics": {str(level): assignments(probabilities, level) for level in THRESHOLDS},
            "usage": response.get("usage"),
        }
        refusals.pop(path, None)
        _write_state(state_path, state)
        if labels is not None:
            names = items[path]["topics"][BROWSE_THRESHOLD]
            topics = ", ".join(labels[name] for name in names) or "Otros"
            print(f"[{index}/{len(pending)}] {title} — {topics}", flush=True)
        elif index == 1 or index % 10 == 0 or index == len(pending):
            print(f"Saved {index}/{len(pending)} decisions.", flush=True)


def integrate(base_dir: Path, articles: dict[str, Article], questions: list[dict[str, str]], state: dict) -> None:
    """Rebuild Browse and verify the generated topic assignments."""
    signature = digest([MODEL, questions])
    items = state["items"]
    refusals = state.get("refusals", {})
    expected = {}
    refused = 0
    for path, article in articles.items():
        fingerprint = article.fingerprint(signature)
        item = items.get(path, {})
        href = viewer_url_for_rel_path(path)
        if item.get("fingerprint") == fingerprint:
            expected[href] = item["topics"][BROWSE_THRESHOLD] or ["_other"]
        elif refusals.get(path) == fingerprint:
            expected[href] = []
            refused += 1
        else:
            raise ValueError("Browse still has pending articles. Resume classification before integrating.")
    if not expected:
        raise ValueError("Browse Posts 2026 contains no articles")

    result = rebuild_browse_for_path(base_dir, "Posts/Posts 2026/index.html")
    if "/browse/posts/Posts 2026/" not in result.get("updated", []):
        raise ValueError("Browse Posts 2026 was not rebuilt")
    page = site_root(base_dir) / "browse" / "posts" / "Posts 2026" / "index.html"
    soup = BeautifulSoup(page.read_text(encoding="utf-8"), "html.parser")
    actual = {
        row.a["href"]: json.loads(row["data-dg-filter-terms"])
        for row in soup.select("ul.dg-index li[data-dg-filter-terms]") if row.a
    }
    if actual != expected:
        raise ValueError("Generated Browse assignments do not match the recorded results")
    print(f"Verified Browse Posts 2026: {len(expected) - refused} classified, {refused} refused.", flush=True)


def classify_with_openai(
    api_key: str | None,
    articles: dict[str, Article],
    paths: list[str],
    questions: list[dict[str, str]],
    state: dict,
    state_path: Path,
    *,
    skip_refusals: bool,
    labels: dict[str, str] | None,
) -> None:
    from openai_client import build_openai_client

    # Reuse the project SDK configuration through its generic HTTPS POST method.
    client = build_openai_client(api_key)
    if client is None:
        raise ValueError("OpenAI client configuration is unavailable")
    with client:
        connection = client.with_options(max_retries=0, timeout=60)

        def make_decision(body: dict) -> dict:
            for delay in (2, 8, 30):
                try:
                    return cast(dict, connection.post("/decisions", cast_to=object, body=body))
                except RateLimitError as exc:
                    if exc.code != "rate_limit_exceeded":
                        raise
                    time.sleep(delay)
            return cast(dict, connection.post("/decisions", cast_to=object, body=body))

        classify(
            articles, paths, questions, state, state_path, make_decision,
            skip_refusals=skip_refusals, labels=labels,
        )


def read_topic_state(path: Path) -> dict:
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"version": 1, "items": {}}
    if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("items"), dict):
        raise ValueError("Invalid post-topic state")
    return state


def classify_ingested_posts(base_dir: Path, moved_files: list[Path], api_key: str | None) -> None:
    """Classify archived Markdown pairs and retry only previously queued posts."""
    year_dir = library_roots(base_dir)["posts"] / "Posts 2026"
    queue = state_root(base_dir) / "post_topics_2026_pending.json"
    new_paths = {
        rel_path_from_abs(base_dir, path) for path in moved_files
        if path.parent == year_dir and path.suffix.lower() in {".html", ".htm"}
        and _is_visible_file_name(path.name)
    }
    if not new_paths and not queue.exists():
        return

    payload = json.loads(queue.read_text(encoding="utf-8")) if queue.exists() else {"paths": []}
    saved = payload.get("paths") if isinstance(payload, dict) else None
    if not isinstance(saved, list) or not all(isinstance(path, str) for path in saved):
        raise ValueError("Invalid post-topic queue")
    paths = sorted(set(saved) | new_paths)
    _write_state(queue, {"paths": paths})
    state_path = state_root(base_dir) / STATE_NAME
    with state_path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = read_topic_state(state_path)
        articles = {
            relative: read_article(base_dir / relative, relative) for relative in paths
            if (base_dir / relative).parent == year_dir and (base_dir / relative).is_file()
        }
        if articles:
            questions, labels = catalog_questions()
            classify_with_openai(
                api_key, articles, sorted(articles), questions, state, state_path,
                skip_refusals=True, labels=labels,
            )
        queue.unlink()


def main() -> None:
    from config import BASE_DIR, OPENAI_KEY

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pilot", action="store_true", help="Classify only the fixed 100-article pilot")
    mode.add_argument("--all", action="store_true", help="Classify all pending Browse Posts 2026 articles")
    mode.add_argument("--integrate", action="store_true", help="Rebuild and verify Browse after classification")
    args = parser.parse_args()

    state_path = state_root(BASE_DIR) / STATE_NAME
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with state_path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            state = read_topic_state(state_path)
            questions, labels = catalog_questions()
            articles = browse_articles(BASE_DIR)
            print(f"Browse Posts 2026: {len(articles)} articles.", flush=True)

            if args.integrate:
                integrate(BASE_DIR, articles, questions, state)
                return

            paths = sorted(articles)
            if args.pilot:
                if "pilot" not in state:
                    paths = sample_articles(articles, PILOT_SIZE, PILOT_SEED)
                    state["pilot"] = {"seed": PILOT_SEED, "paths": paths}
                    _write_state(state_path, state)
                else:
                    paths = state["pilot"]["paths"]
                    if (len(paths) != PILOT_SIZE or len(set(paths)) != PILOT_SIZE
                            or not set(paths) <= articles.keys()):
                        raise ValueError("Saved pilot is invalid or contains articles no longer in Browse")

            classify_with_openai(
                OPENAI_KEY, articles, paths, questions, state, state_path,
                skip_refusals=args.all, labels=labels if args.all else None,
            )
    except BlockingIOError:
        parser.exit(1, "Another post-topic classifier is running.\n")
    except APIStatusError as exc:
        parser.exit(1, f"Decisions API failed (HTTP {exc.status_code}, code {exc.code}, "
                    f"request ID {exc.request_id}). Saved decisions can be resumed.\n")
    except APIError as exc:
        parser.exit(1, f"Decisions API failed ({type(exc).__name__}). Saved decisions can be resumed.\n")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
