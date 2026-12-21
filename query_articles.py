"""Read articles and search documents in the existing Docflow intranet index for the MCP."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urlsplit

import config
from utils.markdown_utils import split_front_matter
from utils.reading_position_store import has_meaningful_reading_position, load_reading_position_for_path
from utils.site_paths import (
    PathValidationError,
    library_roots,
    raw_url_for_rel_path,
    rel_path_from_abs,
    resolve_library_path,
    resolve_raw_path,
    site_root,
    viewer_url_for_rel_path,
)
from utils.site_state import list_done, list_reading


def words(text: str) -> list[str]:
    decomposed = unicodedata.normalize("NFD", text.casefold())
    normalized = "".join(char for char in decomposed if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", normalized)


def article_path(base_dir: Path, reference: str, origin: str) -> Path:
    reference = reference.strip()
    if reference.startswith("Posts/"):
        path = resolve_library_path(base_dir, reference)
    else:
        parts = urlsplit(reference)
        if (parts.scheme or parts.netloc) and f"{parts.scheme}://{parts.netloc}" != origin:
            raise PathValidationError("Use an article URL from this Docflow intranet.")
        if not parts.path.startswith("/posts/raw/"):
            raise PathValidationError("Use a Docflow article URL or the route returned by the search.")
        path = resolve_raw_path(base_dir, parts.path)

    posts = library_roots(base_dir)["posts"].resolve()
    if path is None or not path.is_relative_to(posts) or path.suffix.lower() not in {".html", ".htm"}:
        raise PathValidationError("Use a route to an archived Docflow article.")
    if not path.is_file():
        raise FileNotFoundError("The archived article is no longer available.")
    return path


def markdown_path(base_dir: Path, article: Path) -> Path:
    path = article.with_suffix(".md").resolve()
    if path.suffix.lower() != ".md" or not path.is_relative_to(library_roots(base_dir)["posts"].resolve()):
        raise PathValidationError("The article Markdown is outside the Posts library.")
    return path


def document_metadata(base_dir: Path, document: Path, category: str) -> dict[str, str]:
    sidecar = document.with_suffix(".md").resolve()
    if not sidecar.is_relative_to(library_roots(base_dir)[category].resolve()):
        return {}
    try:
        with sidecar.open(encoding="utf-8", errors="replace") as stream:
            header = stream.read(131_072)
    except (OSError, PathValidationError):
        return {}
    metadata, _ = split_front_matter(header)
    return metadata


def timestamp(value: object) -> tuple[float, str] | None:
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp(), value
        except (ValueError, OverflowError, OSError):
            pass
    return None


def last_read(base_dir: Path, rel_path: str, metadata: dict[str, str]) -> str | None:
    position = load_reading_position_for_path(base_dir, rel_path)
    stored = timestamp(position.get("updated_at")) if has_meaningful_reading_position(position) else None
    recorded = timestamp(metadata.get("docflow_last_read"))
    latest = max((candidate for candidate in (stored, recorded) if candidate), default=None)
    return latest[1] if latest else None


DOCUMENT_CATEGORIES = {
    "articulos": "posts",
    "podcasts": "podcasts",
    "pdf": "pdfs",
}


def indexed_document_path(base_dir: Path, entry: dict[str, str], origin: str) -> Path:
    category = entry["category"]
    if category == "posts":
        return article_path(base_dir, entry["href"], origin)
    href = entry["href"]
    if category == "pdfs" and href.startswith("/pdfs/view/"):
        href = href.replace("/pdfs/view/", "/pdfs/raw/", 1)
    if not href.startswith(f"/{category}/raw/"):
        raise PathValidationError("Invalid indexed document route.")
    path = resolve_raw_path(base_dir, href)
    suffixes = {".pdf"} if category == "pdfs" else {".html", ".htm"}
    if path is None or path.suffix.lower() not in suffixes or not path.is_file():
        raise PathValidationError("Invalid indexed document.")
    return path


def search_articles(
    base_dir: Path, origin: str, *, consulta: str, anio: int | None = None, limite: int = 10,
    tipo: str = "articulos",
) -> dict[str, object]:
    if tipo != "todos" and tipo not in DOCUMENT_CATEGORIES:
        raise ValueError("Choose articulos, podcasts, pdf or todos.")
    categories = set(DOCUMENT_CATEGORIES.values()) if tipo == "todos" else {DOCUMENT_CATEGORIES[tipo]}
    query = words(consulta)
    if not query:
        raise ValueError("Enter at least one word to search Docflow.")
    if not 1 <= limite <= 50:
        raise ValueError("The result limit must be between 1 and 50.")
    phrase = f" {' '.join(query)} "
    terms = set(query)

    index = json.loads((site_root(base_dir) / "search-index.json").read_text(encoding="utf-8"))
    matches: list[list[dict[str, str]]] = [[], [], []]
    for entry in index["entries"]:
        category = entry["category"]
        if category not in categories:
            continue
        if anio is not None and entry["folder"].casefold() != f"{category} {anio}":
            continue
        title_words = words(entry["stem"])
        if phrase in f" {' '.join(title_words)} ":
            matches[0].append(entry)
        elif terms.issubset(title_words):
            matches[1].append(entry)
        elif terms.difference(title_words).issubset(words(entry["summary"])):
            matches[2].append(entry)

    done, reading = list_done(base_dir), list_reading(base_dir)
    results = []
    for group in matches:
        for entry in group:
            try:
                path = indexed_document_path(base_dir, entry, origin)
                rel_path = rel_path_from_abs(base_dir, path)
            except (OSError, PathValidationError):
                continue
            if len(results) == limite:
                return {"resultados": results, "hay_mas": True}
            category = entry["category"]
            metadata = document_metadata(base_dir, path, category)
            state = "done" if rel_path in done else "reading" if rel_path in reading else "browse"
            summary = " ".join(entry["summary"].split())
            if len(summary) > 400:
                summary = summary[:400].rsplit(" ", 1)[0] + "…"
            ingested = timestamp(metadata.get("docflow_ingested_at"))
            results.append({
                "titulo": entry["stem"], "resumen": summary or None, "estado": state,
                "ultima_lectura": last_read(base_dir, rel_path, metadata),
                "fecha_incorporacion": ingested[1] if ingested else None,
                "ruta": rel_path, "url": origin + viewer_url_for_rel_path(rel_path),
                "tipo": next(kind for kind, bucket in DOCUMENT_CATEGORIES.items() if bucket == category),
            })
    return {"resultados": results, "hay_mas": False}


def read_article(base_dir: Path, origin: str, *, referencia: str, desde: int = 0) -> dict[str, object]:
    if desde < 0:
        raise ValueError("The text offset must be zero or greater.")
    path = article_path(base_dir, referencia, origin)
    try:
        markdown = markdown_path(base_dir, path).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise FileNotFoundError("This article has no archived Markdown.") from None
    metadata, body = split_front_matter(markdown)
    rel_path = rel_path_from_abs(base_dir, path)
    end = desde + 12_000
    return {
        "titulo": metadata.get("title") or path.stem,
        "url": origin + raw_url_for_rel_path(rel_path),
        "markdown": body[desde:end],
        "siguiente_desde": end if end < len(body) else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("search", "read"))
    action = parser.parse_args().action
    try:
        origin = os.getenv("DOCFLOW_TAILSCALE_BASE_URL", "").rstrip("/")
        parts = urlsplit(origin)
        if parts.scheme != "https" or not parts.hostname or parts.path or parts.query or parts.fragment or parts.username:
            raise ValueError("Configure the HTTPS Docflow Tailscale origin in DOCFLOW_TAILSCALE_BASE_URL.")
        arguments = json.load(sys.stdin)
        query = search_articles if action == "search" else read_article
        result = query(config.BASE_DIR, origin, **arguments)
    except (json.JSONDecodeError, KeyError, TypeError):
        result = {"error": "The article index or query could not be read."}
    except PathValidationError as exc:
        result = {"error": str(exc)}
    except FileNotFoundError as exc:
        result = {"error": "The Docflow article index is unavailable." if action == "search" else str(exc)}
    except ValueError as exc:
        result = {"error": str(exc)}
    except OSError:
        result = {"error": "Docflow could not read the requested article data."}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
