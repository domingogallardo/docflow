#!/usr/bin/env python3
"""Single local server for docflow intranet.

Features:
- Serves generated site files from BASE_DIR/_site
- Serves raw files from BASE_DIR via dedicated routes (/posts/raw/..., /pdfs/raw/...)
- Exposes API actions under /api/* (to-reading, to-done, to-browse, reopen, delete, rebuild, rebuild-file)
- Exposes local state helpers for highlights and reading-position resume
"""

from __future__ import annotations

import argparse
from datetime import datetime
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
from threading import Lock
import unicodedata
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from urllib.parse import parse_qs, quote, urlparse, unquote

# Support direct execution: `python utils/docflow_server.py ...`
if __package__ in (None, ""):
    _REPO_ROOT = Path(__file__).resolve().parents[1]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))

from utils import (
    add_margins_to_html_files,
    build_browse_index,
    build_done_index,
    build_reading_index,
    ensure_pdf_sidecar_markdown,
    markdown_to_html,
    split_front_matter,
    sync_markdown_only_metadata,
    update_markdown_docflow_last_read,
)
from utils.site_paths import (
    PathValidationError,
    library_roots,
    normalize_rel_path,
    raw_url_for_rel_path,
    rel_path_from_abs,
    resolve_base_dir,
    resolve_library_path,
    resolve_raw_path,
    site_root,
    static_asset_url,
)
from utils.site_state import (
    clear_done_path,
    is_done,
    is_reading,
    load_last_page,
    pop_reading_path,
    save_last_page,
    set_reading_path,
    set_done_path,
)
from utils.highlight_store import clear_highlights_for_path, load_highlights_for_path, save_highlights_for_path
from utils.reading_position_store import (
    clear_reading_history_for_path,
    clear_reading_position_for_path,
    has_meaningful_reading_position,
    load_reading_position_for_path,
    save_reading_position_for_path,
)

DONE_LINKS_FILE_ENV = "DONE_LINKS_FILE"
DONE_LINKS_BASE_URL_ENV = "DONE_LINKS_BASE_URL"
ARTICLE_READING_ASSET_PREFIX = "/assets/article-reading/"
ARTICLE_READING_ASSET_DIR = Path(__file__).resolve().parent / "static" / "article-reading"
ARTICLE_READING_ASSETS = {
    "article.css",
    "inter.css",
    "listings.css",
    "inter-4.1/InterVariable.woff2",
    "inter-4.1/InterVariable-Italic.woff2",
    "inter-4.1/LICENSE.txt",
}
_PDF_PANDOC_CANDIDATES = (
    "/opt/homebrew/bin/pandoc",
    "/usr/local/bin/pandoc",
    "/usr/bin/pandoc",
)
_PDF_PDFLATEX_CANDIDATES = (
    "/Library/TeX/texbin/pdflatex",
    "/opt/homebrew/bin/pdflatex",
    "/usr/local/bin/pdflatex",
    "/usr/bin/pdflatex",
)
_PDF_RSVG_CONVERT_CANDIDATES = (
    "/opt/homebrew/bin/rsvg-convert",
    "/usr/local/bin/rsvg-convert",
    "/usr/bin/rsvg-convert",
)
_PDF_LATEX_MARGIN = "2.5cm"
_PDF_IMAGE_MAX_HEIGHT = "7cm"
_PDF_PAGE_RENDER_SCALE = 2.5


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


_PDF_SANITIZE_TRANSLATION_MAP = {
    ord("\u2208"): "in",
    ord("\u00B7"): "-",
    ord("\u221A"): "sqrt",
    ord("\u2265"): ">=",
    ord("\u2260"): "!=",
    ord("\u2212"): "-",
    ord("\u2211"): "sum",
    ord("\u222B"): "integral",
    ord("\u221E"): "infinity",
    ord("\u03B4"): "delta",
    ord("\u0394"): "Delta",
    ord("\u03C0"): "pi",
    ord("\u03A9"): "Omega",
    ord("\u03BC"): "mu",
    ord("\u03BD"): "nu",
    ord("\u2B50"): "*",
    ord("\u2605"): "*",
    ord("\u2666"): "diamond",
    ord("\uF8FF"): "Apple",
    ord("\u2032"): "'",
    ord("\u2070"): "0",
    ord("\u2074"): "4",
    ord("\u2075"): "5",
    ord("\u2076"): "6",
    ord("\u2078"): "8",
    ord("\u2079"): "9",
    ord("\u2085"): "5",
    ord("\u2009"): " ",
    ord("\u200A"): " ",
    ord("\u2061"): None,
    ord("\uFE0F"): None,
    ord("\uFFFD"): None,
}
_PDF_BMP_SYMBOL_STRIP_RANGES = (
    # Misc symbols + dingbats (includes characters like ⚡, ✅, ✨).
    (0x2600, 0x27BF),
    # Additional arrows/shapes often used as decorative emoji-like glyphs.
    (0x2B00, 0x2BFF),
)
_PDFLATEX_UNICODE_CHAR_RE = re.compile(r"Unicode character .*?\(U\+([0-9A-Fa-f]{4,6})\)")


def _resolve_executable_or_none(name: str, candidates: tuple[str, ...]) -> str | None:
    resolved = shutil.which(name)
    if resolved:
        return resolved
    for raw_path in candidates:
        candidate = Path(raw_path)
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _sanitize_pdf_source_text(text: str) -> str:
    sanitized = text.translate(_PDF_SANITIZE_TRANSLATION_MAP)
    # Normalize compatibility forms (e.g., mathematical alphabets like 𝕖 -> e).
    sanitized = unicodedata.normalize("NFKC", sanitized)
    # pdflatex usually fails with emoji/pictographic symbols.
    def _is_unsupported_symbol(ch: str) -> bool:
        if unicodedata.category(ch) == "Cf":
            return True
        codepoint = ord(ch)
        if 0x1F000 <= codepoint <= 0x1FAFF:
            return True
        return any(start <= codepoint <= end for start, end in _PDF_BMP_SYMBOL_STRIP_RANGES)

    return "".join(ch for ch in sanitized if not _is_unsupported_symbol(ch))


def _browse_parent_url_for_rel_path(rel_path: str) -> str:
    normalized = normalize_rel_path(rel_path)
    parts = Path(normalized).parts
    if len(parts) < 2:
        return "/browse/"

    category_map = {
        "Posts": "posts",
        "Tweets": "tweets",
        "Pdfs": "pdfs",
        "PDFs": "pdfs",
        "Images": "images",
        "Podcasts": "podcasts",
    }
    category = category_map.get(parts[0])
    if category is None:
        return "/browse/"

    parent_parts = parts[1:-1]
    if not parent_parts:
        return f"/browse/{category}/"

    encoded = "/".join(quote(part, safe="~!*()'") for part in parent_parts)
    return f"/browse/{category}/{encoded}/"


def _browse_index_url_for_raw_library_path(request_path: str) -> str:
    prefixes = (
        ("/posts/raw", "posts"),
        ("/tweets/raw", "tweets"),
        ("/pdfs/raw", "pdfs"),
        ("/images/raw", "images"),
        ("/podcasts/raw", "podcasts"),
    )

    for prefix, category in prefixes:
        if request_path == prefix or request_path == f"{prefix}/":
            return f"/browse/{category}/"
        if request_path.startswith(prefix + "/"):
            rel = request_path[len(prefix) + 1 :].strip("/")
            if not rel:
                return f"/browse/{category}/"
            decoded = unquote(rel)
            encoded = quote(decoded, safe="~!*()'/-")
            return f"/browse/{category}/{encoded}/"

    return "/browse/"


def _append_done_link_entry(base_dir: Path, rel_path: str) -> None:
    log_file_raw = str(os.getenv(DONE_LINKS_FILE_ENV, "")).strip()
    if not log_file_raw:
        return

    try:
        canonical_base_dir = resolve_base_dir()
        if base_dir.expanduser().resolve() != canonical_base_dir.expanduser().resolve():
            return
    except Exception:
        return

    normalized = normalize_rel_path(rel_path)
    log_file = Path(log_file_raw).expanduser()
    base_url = str(os.getenv(DONE_LINKS_BASE_URL_ENV, "http://localhost:8080")).strip() or "http://localhost:8080"
    raw_url = raw_url_for_rel_path(normalized)
    absolute_url = base_url.rstrip("/") + raw_url
    existing = ""
    if log_file.exists():
        existing = log_file.read_text(encoding="utf-8", errors="replace")
        # Avoid duplicates even if an optional markdown title is present.
        if f"]({absolute_url}" in existing:
            return

    line = f"- **{datetime.now().strftime('%d/%m/%Y')}**: [{Path(normalized).name}]({absolute_url})"
    log_file.parent.mkdir(parents=True, exist_ok=True)

    if not existing:
        log_file.write_text(line + "\n", encoding="utf-8")
        return

    lines = existing.splitlines()
    insert_at = next((idx for idx, value in enumerate(lines) if value.strip().startswith("- ")), len(lines))
    lines.insert(insert_at, line)

    updated = "\n".join(lines)
    if existing.endswith("\n"):
        updated += "\n"
    log_file.write_text(updated, encoding="utf-8")


class DocflowApp:
    _PATH_ACTION_METHODS = {
        "to-reading": "api_to_reading",
        "to-done": "api_to_done",
        "to-browse": "api_to_browse",
        "reopen": "api_reopen",
        "delete": "api_delete",
        "rebuild-file": "api_rebuild_file",
    }

    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self._last_page_lock = Lock()
        self._reading_history_lock = Lock()

    @property
    def site_dir(self) -> Path:
        return site_root(self.base_dir)

    def rebuild(self) -> None:
        build_browse_index.build_browse_site(self.base_dir)
        build_reading_index.write_site_reading_index(self.base_dir)
        build_done_index.write_site_done_index(self.base_dir)

    def rebuild_for_path(
        self,
        rel_path: str,
        *,
        rebuild_browse: bool = True,
        rebuild_reading: bool = True,
        rebuild_done: bool = True,
    ) -> None:
        if rebuild_browse:
            build_browse_index.rebuild_browse_for_path(self.base_dir, rel_path)
        if rebuild_reading:
            build_reading_index.write_site_reading_index(self.base_dir)
        if rebuild_done:
            build_done_index.write_site_done_index(self.base_dir)

    def rebuild_for_stage_transition(self, rel_path: str, before_stage: str, after_stage: str) -> None:
        impacted_stages = {before_stage, after_stage}
        staged_in_browse = rel_path.startswith(("Posts/", "Pdfs/", "PDFs/"))
        self.rebuild_for_path(
            rel_path,
            rebuild_browse="browse" in impacted_stages or staged_in_browse,
            rebuild_reading="reading" in impacted_stages,
            rebuild_done="done" in impacted_stages,
        )

    def _normalize_rel_path_or_400(self, rel_path: str) -> str:
        try:
            return normalize_rel_path(rel_path)
        except PathValidationError as exc:
            raise ApiError(400, str(exc)) from exc

    def _require_existing_library_file(self, normalized_rel_path: str) -> Path:
        try:
            abs_path = resolve_library_path(self.base_dir, normalized_rel_path)
        except PathValidationError as exc:
            raise ApiError(400, str(exc)) from exc

        if not abs_path.exists():
            raise ApiError(404, f"File not found: {normalized_rel_path}")
        if not abs_path.is_file():
            raise ApiError(400, "Path must be a file")

        return abs_path

    def path_stage(self, rel_path: str) -> str:
        normalized = normalize_rel_path(rel_path)
        if is_done(self.base_dir, normalized):
            return "done"
        if is_reading(self.base_dir, normalized):
            return "reading"
        return "browse"

    def api_to_reading(self, rel_path: str) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        self._require_existing_library_file(normalized)
        before_stage = self.path_stage(normalized)
        changed = set_reading_path(self.base_dir, normalized)
        changed = clear_done_path(self.base_dir, normalized) or changed
        if changed:
            self.rebuild_for_stage_transition(normalized, before_stage, "reading")
        return {"changed": changed, "path": normalized, "stage": "reading"}

    def api_to_done(self, rel_path: str) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        self._require_existing_library_file(normalized)
        before_stage = self.path_stage(normalized)
        reading_entry = pop_reading_path(self.base_dir, normalized)
        reading_started_at = (
            reading_entry.get("reading_at")
            if isinstance(reading_entry, dict) and isinstance(reading_entry.get("reading_at"), str)
            else None
        )
        changed = set_done_path(
            self.base_dir,
            normalized,
            reading_started_at=reading_started_at,
        )
        changed = (reading_entry is not None) or changed
        if changed:
            self.rebuild_for_stage_transition(normalized, before_stage, "done")
            try:
                _append_done_link_entry(self.base_dir, normalized)
            except Exception as exc:
                print(f"Docflow: could not append done link entry: {exc}", file=sys.stderr)
        return {"changed": changed, "path": normalized, "stage": "done"}

    def api_to_browse(self, rel_path: str) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        self._require_existing_library_file(normalized)
        before_stage = self.path_stage(normalized)
        changed = (pop_reading_path(self.base_dir, normalized) is not None)
        changed = clear_done_path(self.base_dir, normalized) or changed
        if changed:
            self.rebuild_for_stage_transition(normalized, before_stage, "browse")
        return {"changed": changed, "path": normalized, "stage": "browse"}

    def api_reopen(self, rel_path: str) -> dict[str, object]:
        result = self.api_to_reading(rel_path)
        result["transition"] = "reopen"
        return result

    @staticmethod
    def _is_tweet_markdown(path: Path) -> bool:
        if not path.is_file():
            return False
        try:
            meta, _ = split_front_matter(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return False
        return meta.get("source", "").strip().lower() == "tweet"

    def api_delete(self, rel_path: str) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        abs_path = self._require_existing_library_file(normalized)
        before_stage = self.path_stage(normalized)
        sibling_md = abs_path.with_suffix(".md")
        sibling_md_rel: str | None = None
        if sibling_md != abs_path:
            try:
                sibling_md_rel = rel_path_from_abs(self.base_dir, sibling_md)
            except Exception:
                sibling_md_rel = None

        try:
            abs_path.unlink()
        except FileNotFoundError as exc:
            raise ApiError(404, f"File not found: {normalized}") from exc
        except OSError as exc:
            raise ApiError(500, f"Could not delete file: {exc}") from exc

        deleted_md = False
        if sibling_md != abs_path and sibling_md.is_file():
            if abs_path.suffix.lower() in {".html", ".htm"} and self._is_tweet_markdown(sibling_md):
                try:
                    original_stat = sibling_md.stat()
                    sync_markdown_only_metadata(sibling_md, base_dir=self.base_dir)
                    os.utime(sibling_md, (original_stat.st_atime, original_stat.st_mtime))
                except OSError as exc:
                    raise ApiError(500, f"Could not update associated tweet Markdown: {exc}") from exc
            else:
                try:
                    sibling_md.unlink()
                    deleted_md = True
                except OSError as exc:
                    raise ApiError(500, f"Could not delete associated Markdown: {exc}") from exc

        removed_done = clear_done_path(self.base_dir, normalized)
        removed_reading = pop_reading_path(self.base_dir, normalized) is not None
        removed_highlights = clear_highlights_for_path(self.base_dir, normalized)

        if sibling_md_rel:
            clear_done_path(self.base_dir, sibling_md_rel)
            pop_reading_path(self.base_dir, sibling_md_rel)
            clear_highlights_for_path(self.base_dir, sibling_md_rel)

        with self._reading_history_lock:
            removed_reading_position = clear_reading_position_for_path(self.base_dir, normalized)
            clear_reading_history_for_path(self.base_dir, normalized)
            if sibling_md_rel:
                clear_reading_position_for_path(self.base_dir, sibling_md_rel)
                clear_reading_history_for_path(self.base_dir, sibling_md_rel)
            build_browse_index.write_site_history_index(self.base_dir)
        self.rebuild_for_path(
            normalized,
            rebuild_browse=True,
            rebuild_reading=(before_stage == "reading") or removed_reading,
            rebuild_done=(before_stage == "done") or removed_done,
        )
        return {
            "path": normalized,
            "deleted_md": deleted_md,
            "removed_done": removed_done,
            "removed_reading": removed_reading,
            "removed_highlights": removed_highlights,
            "removed_reading_position": removed_reading_position,
            "redirect": _browse_parent_url_for_rel_path(normalized),
        }

    def _resolve_rebuild_targets(self, rel_path: str) -> tuple[str, Path, str, Path]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        abs_path = self._require_existing_library_file(normalized)
        suffix = abs_path.suffix.lower()

        if suffix in {".html", ".htm"}:
            html_rel = normalized
            html_abs = abs_path
            md_abs = abs_path.with_suffix(".md")
            md_rel = normalize_rel_path(str(Path(normalized).with_suffix(".md")))
        elif suffix == ".md":
            md_rel = normalized
            md_abs = abs_path
            html_abs = abs_path.with_suffix(".html")
            html_rel = normalize_rel_path(str(Path(normalized).with_suffix(".html")))
        else:
            raise ApiError(400, "Rebuild is only supported for .md/.html files")

        if not md_abs.is_file():
            raise ApiError(404, f"Associated Markdown file not found: {md_rel}")

        return md_rel, md_abs, html_rel, html_abs

    def api_rebuild_file(self, rel_path: str) -> dict[str, object]:
        md_rel, md_abs, html_rel, html_abs = self._resolve_rebuild_targets(rel_path)
        stage = self.path_stage(html_rel)

        try:
            md_text = md_abs.read_text(encoding="utf-8", errors="replace")
            full_html = markdown_to_html(md_text, title=md_abs.stem)
            html_abs.write_text(full_html, encoding="utf-8")

            html_abs_resolved = html_abs.resolve()
            add_margins_to_html_files(
                html_abs.parent,
                file_filter=lambda candidate: candidate.resolve() == html_abs_resolved,
            )
        except Exception as exc:
            raise ApiError(500, f"Could not rebuild HTML from Markdown: {exc}") from exc

        self.rebuild_for_path(
            html_rel,
            rebuild_browse=stage == "browse" or html_rel.startswith("Posts/"),
            rebuild_reading=(stage == "reading"),
            rebuild_done=(stage == "done"),
        )
        return {"rebuilt": True, "path": html_rel, "markdown": md_rel}

    def api_rebuild(self) -> dict[str, object]:
        self.rebuild()
        return {"rebuilt": True}

    def api_get_highlights(self, rel_path: str) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        self._require_existing_library_file(normalized)
        return load_highlights_for_path(self.base_dir, normalized)

    def api_put_highlights(self, rel_path: str, payload: dict[str, object]) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        self._require_existing_library_file(normalized)
        stage = self.path_stage(normalized)
        saved = save_highlights_for_path(self.base_dir, normalized, payload)
        self.rebuild_for_path(
            normalized,
            rebuild_browse=stage == "browse" or normalized.startswith("Posts/"),
            rebuild_reading=(stage == "reading"),
            rebuild_done=(stage == "done"),
        )
        return saved

    def api_get_reading_position(self, rel_path: str) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        self._require_existing_library_file(normalized)
        return load_reading_position_for_path(self.base_dir, normalized)

    def api_put_reading_position(self, rel_path: str, payload: dict[str, object]) -> dict[str, object]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        with self._reading_history_lock:
            abs_path = self._require_existing_library_file(normalized)
            saved = save_reading_position_for_path(self.base_dir, normalized, payload)
            build_browse_index.write_site_history_index(self.base_dir)
        can_persist_last_read = (
            has_meaningful_reading_position(saved)
            or abs_path.suffix.lower() == ".pdf"
        )
        if bool(payload.get("persist_docflow_last_read")) and can_persist_last_read:
            self._update_markdown_docflow_last_read_for_library_path(abs_path, saved)
            if self.path_stage(normalized) == "reading":
                build_reading_index.write_site_reading_index(self.base_dir)
        return saved

    def _update_markdown_docflow_last_read_for_library_path(self, abs_path: Path, payload: dict[str, object]) -> None:
        updated_at = str(payload.get("updated_at") or "").strip()
        if not updated_at:
            return

        md_path, html_path = self._resolve_markdown_docflow_last_read_target(abs_path)
        if md_path is None:
            return

        original_stat = md_path.stat()
        changed = update_markdown_docflow_last_read(md_path, updated_at, html_path=html_path)
        if changed:
            os.utime(md_path, (original_stat.st_atime, original_stat.st_mtime))

    def _resolve_markdown_docflow_last_read_target(self, abs_path: Path) -> tuple[Path | None, Path | None]:
        suffix = abs_path.suffix.lower()
        if suffix == ".md":
            html_path = abs_path.with_suffix(".html")
            return abs_path, html_path if html_path.is_file() else None

        if suffix in {".html", ".htm"}:
            md_path = abs_path.with_suffix(".md")
            if md_path.is_file():
                return md_path, abs_path

        if suffix == ".pdf":
            return ensure_pdf_sidecar_markdown(abs_path, base_dir=self.base_dir), None

        return None, None

    def _resolve_markdown_source_target(self, rel_path: str) -> tuple[str, Path]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        abs_path = self._require_existing_library_file(normalized)
        suffix = abs_path.suffix.lower()

        if suffix == ".md":
            return normalized, abs_path

        if suffix in {".html", ".htm"}:
            sibling_md = abs_path.with_suffix(".md")
            sibling_rel = normalize_rel_path(str(Path(normalized).with_suffix(".md")))
            if sibling_md.is_file():
                return sibling_rel, sibling_md
            raise ApiError(404, f"Associated Markdown file not found: {sibling_rel}")

        raise ApiError(400, "Markdown export is only supported for .md/.html files")

    def _resolve_pdf_source_target(self, rel_path: str) -> tuple[str, Path]:
        normalized = self._normalize_rel_path_or_400(rel_path)
        abs_path = self._require_existing_library_file(normalized)
        suffix = abs_path.suffix.lower()

        if suffix == ".md":
            sibling_html = abs_path.with_suffix(".html")
            if sibling_html.is_file():
                sibling_rel = normalize_rel_path(str(Path(normalized).with_suffix(".html")))
                return sibling_rel, sibling_html
            return normalized, abs_path

        if suffix in {".html", ".htm"}:
            return normalized, abs_path

        raise ApiError(400, "PDF export is only supported for .md/.html files")

    def _render_pdf_bytes(
        self,
        source_abs: Path,
        source_suffix: str,
        pandoc_executable: str,
        pdflatex_executable: str,
    ) -> bytes:
        sanitized_text = _sanitize_pdf_source_text(source_abs.read_text(encoding="utf-8", errors="replace"))
        output_name = "document.pdf"
        source_name = f"source{source_suffix}"

        with tempfile.TemporaryDirectory(prefix="docflow-pdf-") as temp_dir:
            temp_path = Path(temp_dir)
            source_tmp = temp_path / source_name
            output_tmp = temp_path / output_name
            header_tmp = temp_path / "docflow_pdf_header.tex"
            media_filter_tmp = temp_path / "docflow_pdf_media_filter.lua"
            source_tmp.write_text(sanitized_text, encoding="utf-8")
            header_tmp.write_text(_pdf_image_scale_header_tex(), encoding="utf-8")
            keep_svg = _resolve_executable_or_none("rsvg-convert", _PDF_RSVG_CONVERT_CANDIDATES) is not None
            allow_remote_images = True

            def _write_media_filter() -> None:
                media_filter_tmp.write_text(
                    _pdf_media_filter_lua(
                        keep_svg=keep_svg,
                        allow_remote_images=allow_remote_images,
                    ),
                    encoding="utf-8",
                )

            _write_media_filter()

            def _build_pandoc_command(*, markdown_yaml_metadata: bool = False) -> list[str]:
                command = [pandoc_executable, str(source_tmp)]
                if markdown_yaml_metadata:
                    command.append("--from=markdown-yaml_metadata_block")
                command.extend(
                    [
                        f"--pdf-engine={pdflatex_executable}",
                        "-V",
                        f"geometry:margin={_PDF_LATEX_MARGIN}",
                        "-H",
                        str(header_tmp),
                        "--lua-filter",
                        str(media_filter_tmp),
                        "-o",
                        str(output_tmp),
                    ]
                )
                return command

            def _run_pandoc(command: list[str]) -> None:
                completed = subprocess.run(command, check=False, capture_output=True, text=True)
                if completed.returncode == 0:
                    return

                if output_tmp.is_file():
                    try:
                        if output_tmp.read_bytes().startswith(b"%PDF"):
                            return
                    except OSError:
                        pass

                raise subprocess.CalledProcessError(
                    returncode=completed.returncode,
                    cmd=command,
                    output=completed.stdout,
                    stderr=completed.stderr,
                )

            def _run_with_unicode_retry(command: list[str]) -> None:
                nonlocal sanitized_text
                retries = 0
                max_unicode_retries = 6
                while True:
                    try:
                        _run_pandoc(command)
                        return
                    except subprocess.CalledProcessError as exc:
                        codepoints = _extract_pdflatex_unicode_error_codepoints(
                            stderr=exc.stderr or "",
                            stdout=exc.stdout or "",
                        )
                        if not codepoints or retries >= max_unicode_retries:
                            raise

                        updated_text = "".join(ch for ch in sanitized_text if ord(ch) not in codepoints)
                        if updated_text == sanitized_text:
                            raise

                        sanitized_text = updated_text
                        source_tmp.write_text(sanitized_text, encoding="utf-8")
                        retries += 1

            def _run_with_asset_fallback(command: list[str]) -> None:
                nonlocal allow_remote_images, keep_svg
                try:
                    _run_with_unicode_retry(command)
                    return
                except subprocess.CalledProcessError as exc:
                    if not allow_remote_images or not _is_pandoc_image_asset_error(
                        stderr=exc.stderr or "",
                        stdout=exc.stdout or "",
                    ):
                        raise

                    # Last-resort fallback: drop remote images to avoid flaky or unsupported downloads.
                    allow_remote_images = False
                    keep_svg = False
                    _write_media_filter()
                    _run_with_unicode_retry(command)
                    return

            def _run_or_capture_error(command: list[str]) -> subprocess.CalledProcessError | None:
                try:
                    _run_with_asset_fallback(command)
                    return None
                except FileNotFoundError as exc:
                    missing_name = Path(exc.filename).name if exc.filename else "pandoc"
                    raise ApiError(503, f"Missing required executable: {missing_name}") from exc
                except subprocess.CalledProcessError as exc:
                    return exc

            conversion_error = _run_or_capture_error(_build_pandoc_command())
            if conversion_error and source_suffix == ".md" and _is_pandoc_yaml_metadata_parse_error(
                stderr=conversion_error.stderr or "",
                stdout=conversion_error.stdout or "",
            ):
                conversion_error = _run_or_capture_error(_build_pandoc_command(markdown_yaml_metadata=True))
            if conversion_error:
                _raise_pdf_generation_error(conversion_error)

            try:
                return output_tmp.read_bytes()
            except OSError as exc:
                raise ApiError(500, f"Could not read generated PDF: {exc}") from exc

    def api_export_pdf(self, rel_path: str) -> tuple[bytes, str]:
        source_rel, source_abs = self._resolve_pdf_source_target(rel_path)

        pandoc_executable = _resolve_executable_or_none("pandoc", _PDF_PANDOC_CANDIDATES)
        if pandoc_executable is None:
            raise ApiError(503, "Missing required executable: pandoc")
        pdflatex_executable = _resolve_executable_or_none("pdflatex", _PDF_PDFLATEX_CANDIDATES)
        if pdflatex_executable is None:
            raise ApiError(503, "Missing required executable: pdflatex")

        pdf_bytes = self._render_pdf_bytes(
            source_abs,
            source_abs.suffix.lower(),
            pandoc_executable,
            pdflatex_executable,
        )
        filename = f"{Path(source_rel).stem}.pdf"
        return pdf_bytes, filename

    def api_export_markdown(self, rel_path: str) -> tuple[bytes, str]:
        source_rel, source_abs = self._resolve_markdown_source_target(rel_path)
        try:
            markdown_bytes = source_abs.read_bytes()
        except OSError as exc:
            raise ApiError(500, f"Could not read Markdown file: {exc}") from exc
        return markdown_bytes, Path(source_rel).name

    def handle_api(self, action: str, payload: dict[str, object]) -> dict[str, object]:
        action_name = action.strip("/")
        if action_name == "rebuild":
            return self.api_rebuild()
        if action_name == "last-page":
            return self.api_save_last_page(payload)

        raw_path = payload.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ApiError(400, "Field 'path' is required")

        method_name = self._PATH_ACTION_METHODS.get(action_name)
        if method_name is None:
            raise ApiError(404, f"Unknown API action: {action_name}")
        method = getattr(self, method_name)
        return method(raw_path)

    def api_save_last_page(self, payload: dict[str, object]) -> dict[str, object]:
        path, visited_at = payload.get("path"), payload.get("visited_at")
        if not isinstance(path, str) or type(visited_at) is not int or visited_at <= 0:
            raise ApiError(400, "A page path and visit timestamp are required")
        location = self.resolve_resume_location(path)
        if location is None:
            raise ApiError(400, "Page is unavailable for resume")
        with self._last_page_lock:
            previous = load_last_page(self.base_dir)
            if previous is None or visited_at >= previous[1]:
                save_last_page(self.base_dir, location, visited_at)
        return {}

    def resume_location(self) -> str:
        last_page = load_last_page(self.base_dir)
        if last_page is not None:
            location = self.resolve_resume_location(last_page[0])
            if location is not None:
                return location
        return build_browse_index.latest_reading_url(self.base_dir) or "/index.html"

    def resolve_resume_location(self, path: str) -> str | None:
        # A redirect may only target an existing Docflow page on this origin.
        if not re.fullmatch(r"/[!-~]*", path) or path.startswith("//") or any(c in path for c in "\\?#"):
            return None
        if path == "/":
            path = "/index.html"
        try:
            if _is_resume_index_path(path):
                target = self.resolve_site_file(path)
                return path if target is not None and target.name == "index.html" else None
            pdf_view = _resolve_pdf_view_path(self, path)
            if pdf_view is not None:
                return path if pdf_view[1].is_file() else None
            raw_file = resolve_raw_path(self.base_dir, path)
            if raw_file is not None and raw_file.is_file() and raw_file.suffix.lower() in {".html", ".htm"}:
                return path
        except (ValueError, OSError, RuntimeError):
            return None
        return None

    def resolve_site_file(self, request_path: str) -> Path | None:
        if request_path == "/":
            target = self.site_dir / "index.html"
            return target if target.is_file() else None

        rel = request_path.lstrip("/")
        try:
            normalized = normalize_rel_path(unquote(rel))
        except PathValidationError:
            return None

        candidate = (self.site_dir / normalized).resolve()
        site_abs = self.site_dir.resolve()
        if not (candidate == site_abs or str(candidate).startswith(str(site_abs) + os.sep)):
            return None

        if candidate.is_dir():
            index = candidate / "index.html"
            return index if index.is_file() else None

        if candidate.is_file():
            return candidate

        return None


def _is_resume_index_path(path: str) -> bool:
    return path in {"/", "/index.html"} or path.startswith(("/browse/", "/reading/", "/done/"))


def _send_json(
    handler: BaseHTTPRequestHandler,
    status: int,
    payload: dict[str, object],
    *,
    cache_control: str | None = None,
) -> None:
    body = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    if cache_control:
        handler.send_header("Cache-Control", cache_control)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _send_file(
    handler: BaseHTTPRequestHandler,
    path: Path,
    *,
    cache_control: str | None = None,
) -> None:
    data = path.read_bytes()
    content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"

    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    if cache_control:
        handler.send_header("Cache-Control", cache_control)
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _send_bytes(handler: BaseHTTPRequestHandler, data: bytes, content_type: str) -> None:
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _send_resumable_html(handler: BaseHTTPRequestHandler, data: bytes) -> None:
    script = f'<script defer src="{static_asset_url("resume.js")}"></script>'.encode("ascii")
    body_end = data.lower().rfind(b"</body>")
    if body_end == -1:
        data += script
    else:
        data = data[:body_end] + script + data[body_end:]
    _send_bytes(handler, data, "text/html; charset=utf-8")


def _resolve_pdf_view_path(app: DocflowApp, request_path: str) -> tuple[str, Path] | None:
    prefix = "/pdfs/view/"
    if not request_path.startswith(prefix):
        return None

    tail = normalize_rel_path(unquote(request_path[len(prefix) :]))
    root = library_roots(app.base_dir)["pdfs"].resolve()
    target = (root / Path(tail)).resolve()
    if target != root and str(target).startswith(str(root) + os.sep) and target.suffix.lower() == ".pdf":
        return rel_path_from_abs(app.base_dir, target), target
    return None


def _pdf_page_count(pdf_path: Path) -> int:
    try:
        import fitz  # type: ignore

        with fitz.open(pdf_path) as doc:
            return max(1, int(doc.page_count))
    except Exception:
        pass

    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo:
        try:
            result = subprocess.run(
                [pdfinfo, str(pdf_path)],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            match = re.search(r"^Pages:\s*(\d+)\s*$", result.stdout, flags=re.MULTILINE)
            if match:
                return max(1, int(match.group(1)))
        except Exception:
            pass

    data = pdf_path.read_bytes()
    matches = re.findall(rb"/Type\s*/Page\b", data)
    return max(1, len(matches))


def _render_pdf_page_png(pdf_path: Path, page_number: int, *, scale: float = _PDF_PAGE_RENDER_SCALE) -> bytes:
    page_count = _pdf_page_count(pdf_path)
    page = max(1, min(page_number, page_count))

    try:
        import fitz  # type: ignore

        with fitz.open(pdf_path) as doc:
            pix = doc.load_page(page - 1).get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            return pix.tobytes("png")
    except Exception:
        pass

    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        raise ApiError(500, "PDF rendering requires PyMuPDF or pdftoppm")

    with tempfile.TemporaryDirectory(prefix="docflow-pdf-page-") as tmp:
        out_prefix = Path(tmp) / "page"
        subprocess.run(
            [
                pdftoppm,
                "-f",
                str(page),
                "-singlefile",
                "-png",
                "-r",
                str(int(72 * scale)),
                str(pdf_path),
                str(out_prefix),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        return out_prefix.with_suffix(".png").read_bytes()


def _pdf_viewer_html(*, rel_path: str, pdf_path: Path, stage: str, page_count: int) -> bytes:
    title = pdf_path.name
    raw_url = raw_url_for_rel_path(rel_path)
    context_url = _browse_parent_url_for_rel_path(rel_path)
    context_label = "Up to Browse"
    if stage == "reading":
        context_label = "Up to Reading"
        context_url = "/reading/"
        action_buttons = (
            '<button type="button" data-api-action="to-browse">Back to Browse</button>'
            '<button type="button" data-api-action="to-done">Move to Done</button>'
            '<button type="button" data-api-action="delete">Delete</button>'
        )
    elif stage == "done":
        context_label = "Up to Done"
        context_url = "/done/"
        action_buttons = (
            '<button type="button" data-api-action="reopen">Reopen to Reading</button>'
            '<button type="button" data-api-action="delete">Delete</button>'
        )
    else:
        action_buttons = (
            '<button type="button" data-api-action="to-reading">Move to Reading</button>'
            '<button type="button" data-api-action="to-done">Move to Done</button>'
            '<button type="button" data-api-action="delete">Delete</button>'
        )

    esc_title = html.escape(title)
    rel_attr = html.escape(rel_path, quote=True)
    render_scale_attr = f"{_PDF_PAGE_RENDER_SCALE:.2f}"
    raw_attr = html.escape(raw_url, quote=True)
    context_attr = html.escape(context_url, quote=True)
    context_label_attr = html.escape(context_label, quote=True)
    css = (OVERLAY_CSS + "\n" + """
body{margin:0;font:14px -apple-system,system-ui,Segoe UI,Roboto,Helvetica,Arial;color:#222;background:#f3f3f3}
.viewer{display:block;padding:18px;overflow:auto}
.page{width:min(calc((100vw - 36px) * var(--pdf-zoom, 1)), calc(1100px * var(--pdf-zoom, 1)));max-width:none;margin:0 auto;box-shadow:0 2px 18px rgba(0,0,0,.2);background:#fff}
.page img{display:block;width:100%;max-width:none;height:auto}
.status{padding:40px;color:#666;text-align:center}
body > #dg-overlay{position:static;right:auto;top:auto;z-index:2;box-sizing:border-box;width:100%;align-items:stretch;gap:7px;padding:8px 10px;border:0;border-bottom:1px solid #ccc;border-radius:0;background:#fff;box-shadow:none}
#dg-overlay .dg-pdf-title{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#dg-overlay .dg-row{gap:8px}
#dg-overlay .dg-row-status,#dg-overlay .dg-row-actions,#dg-overlay .dg-row-page{justify-content:flex-start}
#dg-overlay .dg-row-actions{width:100%}
#dg-overlay .dg-page-input{width:44px;padding:3px 5px;border:0;border-radius:5px;background:#fff;color:#222;font:12px -apple-system,system-ui,Segoe UI,Roboto,Helvetica,Arial;text-align:right;font-variant-numeric:tabular-nums}
#dg-overlay .dg-page-label{white-space:nowrap}
""".strip()
    )
    js = """
(function(){
  var relPath = document.documentElement.getAttribute('data-docflow-path') || '';
  var pageCount = Number(document.documentElement.getAttribute('data-page-count') || '1') || 1;
  var currentPage = 1;
  var zoomLevels = [0.35, 0.5, 0.75, 1, 1.25, 1.5, 2];
  var zoomIndex = 3;
  var restored = false;
  var busy = false;
  var image = document.getElementById('pdf-page-image');
  var status = document.getElementById('pdf-status');
  var input = document.getElementById('page-input');
  var label = document.getElementById('page-label');
  var prev = document.getElementById('prev-page');
  var next = document.getElementById('next-page');
  var zoomOut = document.getElementById('zoom-out');
  var zoomIn = document.getElementById('zoom-in');
  var pageBox = document.getElementById('pdf-page-box');
  function nowIso(){
    var d = new Date();
    var offset = -d.getTimezoneOffset();
    var sign = offset >= 0 ? '+' : '-';
    var abs = Math.abs(offset);
    var local = new Date(d.getTime() + offset * 60000).toISOString().slice(0, -1);
    return local + sign + String(Math.floor(abs / 60)).padStart(2, '0') + ':' + String(abs % 60).padStart(2, '0');
  }
  function positionUrl(){ return '/api/reading-position?path=' + encodeURIComponent(relPath); }
  function pageImageUrl(page){
    return '/api/pdf-page?path=' + encodeURIComponent(relPath) + '&page=' + encodeURIComponent(String(page));
  }
  function progressForPage(page){
    if (pageCount <= 1) return 0;
    return Math.max(0, Math.min(1, (page - 1) / (pageCount - 1)));
  }
  function updateControls(){
    input.value = String(currentPage);
    label.textContent = '/ ' + pageCount;
    prev.disabled = currentPage <= 1;
    next.disabled = currentPage >= pageCount;
    if (zoomOut) zoomOut.disabled = zoomIndex <= 0;
    if (zoomIn) zoomIn.disabled = zoomIndex >= zoomLevels.length - 1;
    if (pageBox) pageBox.style.setProperty('--pdf-zoom', String(zoomLevels[zoomIndex]));
  }
  function updateActions(){
    document.querySelectorAll('#dg-overlay button').forEach(function(button){
      if (button.id === 'prev-page' || button.id === 'next-page') return;
      if (busy) button.setAttribute('disabled', '');
      else button.removeAttribute('disabled');
    });
  }
  function savePosition(){
    if (!window.fetch || !relPath || !restored) return;
    fetch(positionUrl(), {
      method: 'PUT',
      cache: 'no-store',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({
        updated_at: nowIso(),
        page: currentPage,
        page_count: pageCount,
        progress: progressForPage(currentPage),
        title: document.title,
        persist_docflow_last_read: true
      })
    }).catch(function(){});
  }
  function showPage(page, options){
    page = Math.max(1, Math.min(pageCount, Number(page) || 1));
    currentPage = page;
    updateControls();
    status.hidden = false;
    status.textContent = 'Loading page ' + page + '...';
    image.hidden = true;
    image.onload = function(){
      status.hidden = true;
      image.hidden = false;
      if (!options || !options.skipSave) savePosition();
    };
    image.onerror = function(){
      status.hidden = false;
      status.textContent = 'Could not render page ' + page + '.';
    };
    image.src = pageImageUrl(page) + '&_r=' + Date.now();
  }
  function restore(){
    var explicit = new URLSearchParams(location.search).get('page');
    if (explicit) {
      restored = true;
      showPage(explicit, {skipSave:false});
      return;
    }
    fetch(positionUrl(), {method:'GET', cache:'no-store'})
      .then(function(res){ return res.ok ? res.json() : null; })
      .then(function(payload){
        var saved = payload && Number(payload.page);
        restored = true;
        showPage(saved || 1, {skipSave:false});
      })
      .catch(function(){
        restored = true;
        showPage(1, {skipSave:true});
      });
  }
  prev.addEventListener('click', function(){ showPage(currentPage - 1); });
  next.addEventListener('click', function(){ showPage(currentPage + 1); });
  if (zoomOut) {
    zoomOut.addEventListener('click', function(){
      if (zoomIndex <= 0) return;
      zoomIndex -= 1;
      updateControls();
    });
  }
  if (zoomIn) {
    zoomIn.addEventListener('click', function(){
      if (zoomIndex >= zoomLevels.length - 1) return;
      zoomIndex += 1;
      updateControls();
    });
  }
  input.addEventListener('change', function(){ showPage(input.value); });
  document.addEventListener('keydown', function(event){
    if (event.target && event.target.tagName === 'INPUT') return;
    if (event.key === 'ArrowLeft' || event.key === 'PageUp') showPage(currentPage - 1);
    if (event.key === 'ArrowRight' || event.key === 'PageDown' || event.key === ' ') showPage(currentPage + 1);
  });
  document.querySelectorAll('[data-api-action]').forEach(function(button){
    button.addEventListener('click', function(){
      if (busy) return;
      var action = button.getAttribute('data-api-action') || '';
      if (action === 'delete') {
        var name = relPath.split('/').pop() || relPath || 'this file';
        if (!window.confirm('Are you sure you want to delete "' + name + '"?')) return;
      }
      busy = true;
      updateActions();
      fetch('/api/' + action, {
        method:'POST',
        cache:'no-store',
        headers:{'Content-Type':'application/json'},
        body:JSON.stringify({path:relPath})
      }).then(function(res){ return res.ok ? res.json() : null; })
        .then(function(payload){
          if (action === 'delete') {
            var redirectTo = payload && payload.data && payload.data.redirect;
            location.href = typeof redirectTo === 'string' && redirectTo ? redirectTo : '/browse/';
            return;
          }
          if (action === 'to-browse') location.href = '/browse/';
          else if (action === 'to-done') location.href = '/done/';
          else location.href = '/reading/';
        })
        .catch(function(){
          busy = false;
          updateActions();
        });
    });
  });
  updateActions();
  restore();
})();
""".strip()
    body = f"""<!DOCTYPE html>
<html data-docflow-path="{rel_attr}" data-page-count="{page_count}" data-render-scale="{render_scale_attr}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc_title}</title>
<style>{css}</style>
</head>
<body>
<div id="dg-overlay">
<div class="dg-pdf-title" title="{esc_title}">📕 {esc_title}</div>
<div class="dg-row dg-row-page">
<div class="dg-hl-nav is-visible" aria-hidden="false">
<span class="dg-hl-label">Page:</span>
<span class="dg-hl-count"><input id="page-input" class="dg-page-input" type="number" min="1" max="{page_count}" value="1" aria-label="Page"><span id="page-label" class="dg-page-label">/ {page_count}</span></span>
<button type="button" id="prev-page" class="dg-hl-btn" aria-label="Previous page" title="Previous page">↑</button>
<button type="button" id="next-page" class="dg-hl-btn" aria-label="Next page" title="Next page">↓</button>
<button type="button" id="zoom-out" class="dg-hl-btn" aria-label="Zoom out" title="Zoom out">−</button>
<button type="button" id="zoom-in" class="dg-hl-btn" aria-label="Zoom in" title="Zoom in">+</button>
<a class="dg-link" href="{raw_attr}">Raw</a>
</div>
</div>
<div id="dg-overlay-actions" class="dg-row dg-row-actions">
<a class="dg-link" href="{context_attr}">{context_label_attr}</a>
{action_buttons}
</div>
</div>
<main class="viewer">
<div id="pdf-page-box" class="page">
<div id="pdf-status" class="status">Loading...</div>
<img id="pdf-page-image" alt="PDF page" hidden>
</div>
</main>
<script>{js}</script>
</body>
</html>"""
    return body.encode("utf-8")


def _normalized_download_filename(filename: str, *, default_filename: str) -> str:
    cleaned = (
        str(filename or "")
        .replace("\x00", "")
        .replace('"', "")
        .replace("\r", "")
        .replace("\n", "")
        .replace(";", "_")
    )
    cleaned = cleaned.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = cleaned.strip().strip(".")
    if not cleaned:
        return default_filename

    default_path = Path(default_filename)
    default_suffix = default_path.suffix
    candidate = Path(cleaned)
    if default_suffix:
        stem = candidate.stem if candidate.suffix else candidate.name
        stem = stem.strip().strip(".")
        if not stem:
            stem = default_path.stem
        cleaned = f"{stem}{default_suffix}"
    return cleaned


def _content_disposition_filename_parts(filename: str, *, default_filename: str) -> tuple[str, str]:
    normalized_filename = _normalized_download_filename(
        filename,
        default_filename=default_filename,
    )
    dash_normalized = normalized_filename.translate(
        {
            ord("\u2010"): "-",
            ord("\u2011"): "-",
            ord("\u2012"): "-",
            ord("\u2013"): "-",
            ord("\u2014"): "-",
            ord("\u2212"): "-",
        }
    )
    normalized_path = Path(normalized_filename)
    normalized_suffix = normalized_path.suffix or Path(default_filename).suffix
    normalized_stem = (
        dash_normalized[:-len(normalized_suffix)]
        if normalized_suffix
        else dash_normalized
    )
    fallback_stem = unicodedata.normalize("NFKD", normalized_stem)
    fallback_stem = fallback_stem.encode("ascii", "ignore").decode("ascii")
    fallback_stem = fallback_stem.strip().strip(".")
    if not fallback_stem:
        fallback_stem = Path(default_filename).stem
    fallback = f"{fallback_stem}{normalized_suffix}"
    utf8_filename = quote(normalized_filename, safe="")
    return fallback, utf8_filename


def _is_pandoc_yaml_metadata_parse_error(*, stderr: str, stdout: str) -> bool:
    detail = ((stderr or "") + "\n" + (stdout or "")).lower()
    return "error parsing yaml metadata" in detail or "yaml parse exception" in detail


def _extract_pdflatex_unicode_error_codepoints(*, stderr: str, stdout: str) -> set[int]:
    detail = (stderr or "") + "\n" + (stdout or "")
    codepoints: set[int] = set()
    for match in _PDFLATEX_UNICODE_CHAR_RE.finditer(detail):
        try:
            codepoints.add(int(match.group(1), 16))
        except ValueError:
            continue
    return codepoints


def _is_pandoc_image_asset_error(*, stderr: str, stdout: str) -> bool:
    detail = ((stderr or "") + "\n" + (stdout or "")).lower()
    markers = (
        "could not convert image",
        "unknown graphics extension",
        "reading image file failed",
        "package svg error",
    )
    return any(marker in detail for marker in markers)


def _raise_pdf_generation_error(exc: subprocess.CalledProcessError) -> None:
    stderr = (exc.stderr or "").strip()
    stdout = (exc.stdout or "").strip()
    detail = stderr or stdout or "Unknown pandoc failure"
    lowered = detail.lower()
    if "pdflatex" in lowered and ("not found" in lowered or "missing" in lowered):
        raise ApiError(503, f"PDF engine unavailable: {detail}") from exc
    raise ApiError(500, f"Could not generate PDF: {detail}") from exc


def _pdf_image_scale_header_tex() -> str:
    return (
        "\\usepackage{graphicx}\n"
        "\\makeatletter\n"
        "\\newlength\\docflowmaximgheight\n"
        f"\\setlength\\docflowmaximgheight{{{_PDF_IMAGE_MAX_HEIGHT}}}\n"
        "\\def\\docflowmaxwidth{\\ifdim\\Gin@nat@width>\\linewidth\\linewidth\\else\\Gin@nat@width\\fi}\n"
        "\\def\\docflowmaxheight{\\ifdim\\Gin@nat@height>\\docflowmaximgheight\\docflowmaximgheight\\else\\Gin@nat@height\\fi}\n"
        "\\setkeys{Gin}{width=\\docflowmaxwidth,height=\\docflowmaxheight,keepaspectratio}\n"
        "\\makeatother\n"
    )


def _pdf_media_filter_lua(*, keep_svg: bool, allow_remote_images: bool = True) -> str:
    keep_svg_flag = "true" if keep_svg else "false"
    allow_remote_flag = "true" if allow_remote_images else "false"
    return (
        f"local KEEP_SVG = {keep_svg_flag}\n"
        f"local ALLOW_REMOTE_IMAGES = {allow_remote_flag}\n"
        "local allowed_ext = {\n"
        "  png = true,\n"
        "  jpg = true,\n"
        "  jpeg = true,\n"
        "  pdf = true,\n"
        "}\n"
        "local function lower(s)\n"
        "  if not s then return \"\" end\n"
        "  return string.lower(s)\n"
        "end\n"
        "local function strip_query_and_fragment(s)\n"
        "  local out = s:gsub('#.*$', '')\n"
        "  out = out:gsub('%?.*$', '')\n"
        "  return out\n"
        "end\n"
        "local function is_known_extensionless_remote_image_src(path)\n"
        "  if path:match('^https?://res%.cloudinary%.com/.+/image/upload/') then\n"
        "    return true\n"
        "  end\n"
        "  if path:match('^https?://res%.cloudinary%.com/.+/image/fetch/') then\n"
        "    return true\n"
        "  end\n"
        "  return false\n"
        "end\n"
        "local function is_known_proxy_image_src(path, ext)\n"
        "  if is_known_extensionless_remote_image_src(path) then\n"
        "    return true\n"
        "  end\n"
        "  if ext == 'webp' and path:match('^https?://substackcdn%.com/image/fetch/') then\n"
        "    return true\n"
        "  end\n"
        "  return false\n"
        "end\n"
        "local function is_supported_image_src(src)\n"
        "  local s = lower(src)\n"
        "  if s == \"\" then return false end\n"
        "  s = s:gsub('&amp;', '&')\n"
        "  if (not ALLOW_REMOTE_IMAGES) and s:match('^https?://') then\n"
        "    return false\n"
        "  end\n"
        "  if s:match('^data:image/') then\n"
        "    if s:match('^data:image/png') or s:match('^data:image/jpeg') then\n"
        "      return true\n"
        "    end\n"
        "    if KEEP_SVG and s:match('^data:image/svg%+xml') then\n"
        "      return true\n"
        "    end\n"
        "    return false\n"
        "  end\n"
        "  local path = strip_query_and_fragment(s)\n"
        "  local ext = path:match('%.([a-z0-9]+)$')\n"
        "  if ext then\n"
        "    if ext == 'svg' then\n"
        "      return KEEP_SVG\n"
        "    end\n"
        "    if is_known_proxy_image_src(path, ext) then\n"
        "      return true\n"
        "    end\n"
        "    return allowed_ext[ext] == true\n"
        "  end\n"
        "  local fmt = s:match('[?&]format=([a-z0-9]+)')\n"
        "  if is_known_proxy_image_src(path, ext) then\n"
        "    return true\n"
        "  end\n"
        "  if fmt then\n"
        "    if fmt == 'svg' then\n"
        "      return KEEP_SVG\n"
        "    end\n"
        "    if allowed_ext[fmt] ~= true then\n"
        "      return false\n"
        "    end\n"
        "    if s:match('://pbs%.twimg%.com/media/') then\n"
        "      return true\n"
        "    end\n"
        "    return false\n"
        "  end\n"
        "  return false\n"
        "end\n"
        "function Image(el)\n"
        "  if is_supported_image_src(el.src) then\n"
        "    return el\n"
        "  end\n"
        "  return {}\n"
        "end\n"
        "function Header(el)\n"
        "  for i, inline in ipairs(el.content) do\n"
        "    if inline.t == 'Str' then\n"
        "      inline.text = inline.text:gsub('%%', ' percent ')\n"
        "      el.content[i] = inline\n"
        "    end\n"
        "  end\n"
        "  return el\n"
        "end\n"
    )


def _send_pdf(handler: BaseHTTPRequestHandler, *, filename: str, data: bytes) -> None:
    fallback_filename, utf8_filename = _content_disposition_filename_parts(
        filename,
        default_filename="document.pdf",
    )
    content_disposition = (
        f'inline; filename="{fallback_filename}"; '
        f"filename*=UTF-8''{utf8_filename}"
    )
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "application/pdf")
    handler.send_header("Content-Disposition", content_disposition)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def _send_markdown_download(handler: BaseHTTPRequestHandler, *, filename: str, data: bytes) -> None:
    fallback_filename, utf8_filename = _content_disposition_filename_parts(
        filename,
        default_filename="document.md",
    )
    content_disposition = (
        f'attachment; filename="{fallback_filename}"; '
        f"filename*=UTF-8''{utf8_filename}"
    )
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "text/markdown; charset=utf-8")
    handler.send_header("Content-Disposition", content_disposition)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


OVERLAY_CSS = """
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
  overflow-x: auto;
  max-width: 100%;
}
pre code {
  white-space: inherit;
}
#dg-overlay {
  position: fixed;
  right: 12px;
  top: 12px;
  z-index: 2147483000;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 8px;
  padding: 8px;
  border: 1px solid #cfcfcf;
  border-radius: 10px;
  background: #ffffff;
  box-shadow: 0 4px 16px rgba(0,0,0,0.15);
  font: 12px -apple-system,system-ui,Segoe UI,Roboto,Helvetica,Arial;
}
#dg-overlay .dg-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}
#dg-overlay .dg-row-status {
  justify-content: flex-start;
}
#dg-overlay .dg-row-highlights {
  justify-content: flex-start;
}
#dg-overlay .dg-row-actions[hidden] {
  display: none;
}
#dg-overlay button {
  padding: 4px 8px;
  border: 1px solid #bfbfbf;
  border-radius: 6px;
  background: #f6f6f6;
  color: #333;
  cursor: pointer;
}
#dg-overlay button[disabled] {
  opacity: .6;
  cursor: default;
}
#dg-overlay .dg-link {
  display: inline-flex;
  align-items: center;
  padding: 4px 8px;
  border: 1px solid #bfbfbf;
  border-radius: 6px;
  background: #fafafa;
  color: #333;
  text-decoration: none;
}
#dg-overlay .dg-row-status .dg-link,
#dg-overlay .dg-row-highlights button,
#dg-overlay .dg-actions-toggle {
  border: 0;
  background: #f3f3f3;
  box-shadow: 0 1px 4px rgba(0,0,0,0.12);
}
#dg-overlay .dg-actions-toggle {
  margin-left: auto;
}
#dg-overlay .dg-hl-nav {
  display: none;
  align-items: center;
  gap: 6px;
}
#dg-overlay .dg-hl-nav.is-visible {
  display: inline-flex;
}
#dg-overlay .dg-hl-label {
  color: #333;
  white-space: nowrap;
}
#dg-overlay .dg-hl-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 56px;
  padding: 4px 8px;
  border-radius: 6px;
  background: #f0f0f0;
  color: #444;
  font-variant-numeric: tabular-nums;
}
#dg-overlay .dg-hl-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  min-width: 30px;
  padding: 4px 0;
  line-height: 1;
}
#dg-overlay .dg-hl-icon {
  width: 14px;
  height: 14px;
  display: block;
  stroke: #333;
  fill: none;
  stroke-width: 2.1;
  stroke-linecap: round;
  stroke-linejoin: round;
  pointer-events: none;
}
""".strip()


OVERLAY_JS = """
(function() {
  const script = document.currentScript;
  const relPath = script.getAttribute('data-path') || '';
  if (!relPath) return;

  window.addEventListener('pageshow', (event) => {
    let navType = '';
    try {
      const entries = performance.getEntriesByType('navigation');
      if (entries && entries.length > 0) navType = entries[0].type || '';
    } catch (error) {}
    if (event.persisted || navType === 'back_forward') {
      window.location.reload();
    }
  });

  let stage = script.getAttribute('data-stage') || 'browse';
  const browseIndexUrl = script.getAttribute('data-browse-url') || '/browse/';
  const hasMarkdownDownload = script.getAttribute('data-has-markdown') === 'true';
  let busy = false;
  let highlightBusy = false;
  let highlightProgress = { current: 0, total: 0, label: '0 / 0' };
  let highlightProgressListenerAttached = false;
  let hashListenerAttached = false;
  let highlightRefreshTimer = 0;
  let actionsExpanded = false;

  function callApi(action, path) {
    const body = path ? { path } : {};
    return fetch(`/api/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
  }

  function makeButton(label, action) {
    const button = document.createElement('button');
    button.textContent = label;
    button.addEventListener('click', async () => {
      if (busy) return;
      if (action === 'delete') {
        const name = relPath.split('/').pop() || relPath || 'this file';
        if (!window.confirm(`Are you sure you want to delete "${name}"?`)) {
          return;
        }
      }
      busy = true;
      render();
      try {
        const res = await callApi(action, relPath);
        if (!res.ok) {
          alert(`Action failed: ${action}`);
          busy = false;
          render();
          return;
        }
        if (action === 'to-reading' || action === 'reopen') stage = 'reading';
        if (action === 'to-done') stage = 'done';
        if (action === 'to-browse') stage = 'browse';
        if (action === 'delete') {
          let redirectTo = '/browse/';
          try {
            const payload = await res.json();
            const maybe = payload && payload.data && payload.data.redirect;
            if (typeof maybe === 'string' && maybe) redirectTo = maybe;
          } catch (error) {}
          window.location.assign(redirectTo);
          return;
        }
        window.location.reload();
      } catch (error) {
        alert(`Action error: ${action}`);
        busy = false;
        render();
      }
    });
    return button;
  }

  function currentIndexUrl() {
    if (stage === 'reading') return '/reading/';
    if (stage === 'done') return '/done/';
    return browseIndexUrl;
  }

  function currentInsideLabel() {
    if (stage === 'reading') return 'Up to Reading';
    if (stage === 'done') return 'Up to Done';
    return 'Up to Browse';
  }

  function withRefreshParam(url) {
    try {
      const target = new URL(url, window.location.origin);
      target.searchParams.set('_r', String(Date.now()));
      return `${target.pathname}${target.search}${target.hash}`;
    } catch (error) {
      return url;
    }
  }

  function makeInsideLink() {
    const link = document.createElement('a');
    link.className = 'dg-link';
    link.textContent = currentInsideLabel();
    link.href = withRefreshParam(currentIndexUrl());
    return link;
  }

  function makePdfLink() {
    const link = document.createElement('a');
    link.className = 'dg-link';
    link.textContent = 'PDF';
    link.href = `/api/export-pdf?path=${encodeURIComponent(relPath)}&_r=${Date.now()}`;
    link.target = '_blank';
    link.rel = 'noopener';
    return link;
  }

  function makeMarkdownLink() {
    const link = document.createElement('a');
    link.className = 'dg-link';
    link.textContent = 'MD';
    link.href = `/api/export-markdown?path=${encodeURIComponent(relPath)}&_r=${Date.now()}`;
    link.download = '';
    return link;
  }

  function makeActionsToggle() {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'dg-actions-toggle';
    button.textContent = actionsExpanded ? 'Hide actions' : 'Actions';
    button.setAttribute('aria-controls', 'dg-overlay-actions');
    button.setAttribute('aria-expanded', actionsExpanded ? 'true' : 'false');
    button.title = actionsExpanded ? 'Hide article actions' : 'Show article actions';
    button.addEventListener('click', () => {
      if (busy) return;
      actionsExpanded = !actionsExpanded;
      render();
    });
    return button;
  }

  function makeChevronIcon(direction) {
    const ns = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('viewBox', '0 0 16 16');
    svg.setAttribute('aria-hidden', 'true');
    svg.classList.add('dg-hl-icon');
    const path = document.createElementNS(ns, 'path');
    path.setAttribute('d', direction === 'up' ? 'M3.5 10.5L8 6l4.5 4.5' : 'M3.5 5.5L8 10l4.5-4.5');
    svg.appendChild(path);
    return svg;
  }

  function hasHighlightApi() {
    const api = window.ArticleJS;
    return !!(
      api
      && typeof api.getHighlightProgress === 'function'
      && typeof api.nextHighlight === 'function'
      && typeof api.previousHighlight === 'function'
    );
  }

  function normalizeHighlightProgress(progress) {
    let total = Number(progress && progress.total);
    let current = Number(progress && progress.current);
    if (!Number.isFinite(total) || total < 0) total = 0;
    if (!Number.isFinite(current) || current < 0) current = 0;
    if (total === 0) current = 0;
    if (current > total) current = total;
    return {
      current,
      total,
      label: `${current} / ${total}`
    };
  }

  async function refreshHighlightProgress() {
    if (!hasHighlightApi()) {
      highlightProgress = normalizeHighlightProgress(null);
      render();
      return;
    }
    try {
      highlightProgress = normalizeHighlightProgress(await window.ArticleJS.getHighlightProgress());
    } catch (error) {
      highlightProgress = normalizeHighlightProgress(null);
    }
    render();
  }

  function scheduleHighlightProgressRefresh(delayMs) {
    const delay = Number.isFinite(Number(delayMs)) ? Math.max(0, Number(delayMs)) : 0;
    if (highlightRefreshTimer) {
      window.clearTimeout(highlightRefreshTimer);
      highlightRefreshTimer = 0;
    }
    highlightRefreshTimer = window.setTimeout(() => {
      highlightRefreshTimer = 0;
      refreshHighlightProgress();
    }, delay);
  }

  async function moveHighlight(direction) {
    if (busy || highlightBusy || !hasHighlightApi()) return;
    highlightBusy = true;
    render();
    try {
      const api = window.ArticleJS;
      let result;
      if (direction < 0) {
        result = await api.previousHighlight();
      } else {
        result = await api.nextHighlight();
      }
      if (result && result.progress) {
        highlightProgress = normalizeHighlightProgress(result.progress);
      } else {
        highlightProgress = normalizeHighlightProgress(await api.getHighlightProgress());
      }
    } catch (error) {}
    highlightBusy = false;
    render();
  }

  function makeHighlightNav() {
    const nav = document.createElement('div');
    const visible = highlightProgress.total > 0;
    nav.className = `dg-hl-nav${visible ? ' is-visible' : ''}`;
    nav.setAttribute('aria-hidden', visible ? 'false' : 'true');

    const label = document.createElement('span');
    label.className = 'dg-hl-label';
    label.textContent = 'Jump to highlight:';
    nav.appendChild(label);

    const count = document.createElement('span');
    count.className = 'dg-hl-count';
    count.textContent = highlightProgress.label;
    nav.appendChild(count);

    const prevBtn = document.createElement('button');
    prevBtn.type = 'button';
    prevBtn.className = 'dg-hl-btn';
    prevBtn.appendChild(makeChevronIcon('up'));
    prevBtn.setAttribute('aria-label', 'Previous highlight');
    prevBtn.title = 'Previous highlight';
    prevBtn.addEventListener('click', () => { moveHighlight(-1); });
    nav.appendChild(prevBtn);

    const nextBtn = document.createElement('button');
    nextBtn.type = 'button';
    nextBtn.className = 'dg-hl-btn';
    nextBtn.appendChild(makeChevronIcon('down'));
    nextBtn.setAttribute('aria-label', 'Next highlight');
    nextBtn.title = 'Next highlight';
    nextBtn.addEventListener('click', () => { moveHighlight(1); });
    nav.appendChild(nextBtn);

    if (!visible || busy || highlightBusy || !hasHighlightApi()) {
      prevBtn.setAttribute('disabled', '');
      nextBtn.setAttribute('disabled', '');
    }

    return { node: nav, visible };
  }

  function stageActions() {
    if (stage === 'reading') {
      return [
        ['Back to Browse', 'to-browse'],
        ['Move to Done', 'to-done']
      ];
    }
    if (stage === 'done') {
      return [
        ['Reopen to Reading', 'reopen']
      ];
    }
    return [
      ['Move to Reading', 'to-reading'],
      ['Move to Done', 'to-done']
    ];
  }

  function render() {
    bar.innerHTML = '';
    const statusRow = document.createElement('div');
    statusRow.className = 'dg-row dg-row-status';
    statusRow.appendChild(makeInsideLink());
    statusRow.appendChild(makePdfLink());
    if (hasMarkdownDownload) {
      statusRow.appendChild(makeMarkdownLink());
    }
    statusRow.appendChild(makeActionsToggle());
    bar.appendChild(statusRow);

    const actionsRow = document.createElement('div');
    actionsRow.id = 'dg-overlay-actions';
    actionsRow.className = 'dg-row dg-row-actions';
    if (!actionsExpanded) {
      actionsRow.hidden = true;
    }
    for (const [label, action] of stageActions()) {
      actionsRow.appendChild(makeButton(label, action));
    }
    if (stage === 'browse') actionsRow.appendChild(makeButton('Delete', 'delete'));
    bar.appendChild(actionsRow);

    const navControl = makeHighlightNav();
    const highlightsRow = document.createElement('div');
    highlightsRow.className = 'dg-row dg-row-highlights';
    if (navControl.visible) {
      highlightsRow.appendChild(navControl.node);
      bar.appendChild(highlightsRow);
    }

    if (busy) {
      for (const btn of bar.querySelectorAll('button')) btn.setAttribute('disabled', '');
    }
  }

  const bar = document.createElement('div');
  bar.id = 'dg-overlay';

  function onHighlightProgress(event) {
    highlightProgress = normalizeHighlightProgress(event && event.detail ? event.detail : null);
    render();
  }

  function onHashChange() {
    // Deep links can target a specific highlight id (#hl=...).
    // Refresh shortly after hash changes to reflect the focused index.
    scheduleHighlightProgressRefresh(60);
  }

  function mount() {
    if (!document.body) return;
    if (!bar.isConnected) document.body.appendChild(bar);
    if (!highlightProgressListenerAttached) {
      document.addEventListener('articlejs:highlight-progress', onHighlightProgress);
      highlightProgressListenerAttached = true;
    }
    if (!hashListenerAttached && window && window.addEventListener) {
      window.addEventListener('hashchange', onHashChange, { passive: true });
      hashListenerAttached = true;
    }
    render();
    refreshHighlightProgress();
    // Re-sync once highlights finish hydration/focus on load.
    scheduleHighlightProgressRefresh(180);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mount, { once: true });
  } else {
    mount();
  }
})();
""".strip()


def _ensure_viewport_meta(html_text: str) -> str:
    lower = html_text.lower()
    if 'name="viewport"' in lower or "name='viewport'" in lower:
        return html_text

    viewport = '<meta name="viewport" content="width=device-width, initial-scale=1">'
    head_start = lower.find("<head")
    if head_start != -1:
        head_end = lower.find(">", head_start)
        if head_end != -1:
            return html_text[: head_end + 1] + viewport + html_text[head_end + 1 :]

    html_start = lower.find("<html")
    if html_start != -1:
        html_end = lower.find(">", html_start)
        if html_end != -1:
            return html_text[: html_end + 1] + f"<head>{viewport}</head>" + html_text[html_end + 1 :]

    body_start = lower.find("<body")
    if body_start != -1:
        return html_text[:body_start] + f"<head>{viewport}</head>" + html_text[body_start:]

    return f"<head>{viewport}</head>{html_text}"


def _inject_html_overlay(*, html_text: str, rel_path: str, stage: str, has_markdown_download: bool) -> bytes:
    html_text = _ensure_viewport_meta(html_text)
    stylesheet = ""
    if rel_path.startswith("Posts/"):
        stylesheet = f'<link rel="stylesheet" href="{ARTICLE_READING_ASSET_PREFIX}article.css">'
        head_end = html_text.lower().find("</head>")
        if head_end != -1:
            html_text = html_text[:head_end] + stylesheet + html_text[head_end:]
            stylesheet = ""
    path_attr = html.escape(rel_path, quote=True)
    browse_url_attr = html.escape(_browse_parent_url_for_rel_path(rel_path), quote=True)
    has_markdown_attr = "true" if has_markdown_download else "false"
    article_js = ""
    if "/assets/article.js" not in html_text:
        article_js = f"<script defer src=\"/assets/article.js\" data-docflow-path=\"{path_attr}\"></script>"
    tags = (
        stylesheet
        + article_js
        + f"<style>{OVERLAY_CSS}</style>"
        + f"<script defer data-path=\"{path_attr}\" data-stage=\"{html.escape(stage, quote=True)}\" "
        + f"data-browse-url=\"{browse_url_attr}\" data-has-markdown=\"{has_markdown_attr}\">{OVERLAY_JS}</script>"
    )
    lower = html_text.lower()
    idx = lower.rfind("</body>")
    merged = html_text + tags if idx == -1 else html_text[:idx] + tags + html_text[idx:]
    return merged.encode("utf-8", "surrogateescape")


def _send_overlay_html(handler: BaseHTTPRequestHandler, app: DocflowApp, abs_path: Path, rel_path: str) -> None:
    try:
        text = abs_path.read_text(encoding="utf-8", errors="surrogateescape")
    except Exception:
        _send_file(handler, abs_path)
        return

    stage = app.path_stage(rel_path)
    try:
        app._resolve_markdown_source_target(rel_path)
        has_markdown_download = True
    except ApiError:
        has_markdown_download = False
    payload = _inject_html_overlay(
        html_text=text,
        rel_path=rel_path,
        stage=stage,
        has_markdown_download=has_markdown_download,
    )

    _send_resumable_html(handler, payload)


def _parse_json_body(handler: BaseHTTPRequestHandler) -> dict[str, object]:
    if handler.headers.get_content_type() != "application/json":
        raise ApiError(415, "Content-Type must be application/json")
    raw_len = handler.headers.get("Content-Length", "0")
    try:
        length = int(raw_len)
    except ValueError:
        raise ApiError(400, "Invalid Content-Length")

    if length < 0:
        raise ApiError(400, "Invalid Content-Length")
    if length > 2 * 1024 * 1024:
        raise ApiError(413, "JSON body exceeds 2 MiB")
    if length == 0:
        return {}

    body = handler.rfile.read(length)
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as exc:
        raise ApiError(400, "Invalid JSON body") from exc

    if not isinstance(payload, dict):
        raise ApiError(400, "JSON body must be an object")

    return payload


def _get_query_path(parsed) -> str:
    query = parse_qs(parsed.query)
    value = query.get("path", [""])[0]
    if not isinstance(value, str) or not value.strip():
        raise ApiError(400, "Query parameter 'path' is required")
    return value


def make_handler(app: DocflowApp, public_origin: str = ""):
    public_origin = public_origin.rstrip("/").lower()
    public_host = ""
    if public_origin:
        origin = urlparse(public_origin)
        if (origin.scheme not in {"http", "https"} or not origin.hostname
                or origin.username or origin.password or origin.path or origin.query or origin.fragment):
            raise ValueError("public_origin must be an HTTP(S) origin without credentials or a path")
        public_host = origin.netloc

    class DocflowHandler(BaseHTTPRequestHandler):
        def end_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")
            super().end_headers()

        def trusted_request(self, *, write: bool = False) -> bool:
            port = self.server.server_port
            hosts = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
            if public_host:
                hosts.add(public_host)
            host_values = self.headers.get_all("Host", [])
            if len(host_values) != 1 or host_values[0].lower() not in hosts:
                _send_json(self, 403, {"ok": False, "error": "Host not allowed"})
                return False
            if write:
                origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}"}
                if public_origin:
                    origins.add(public_origin)
                origin_values = self.headers.get_all("Origin", [])
                if (len(origin_values) > 1
                        or (origin_values and origin_values[0].lower() not in origins)
                        or self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site"):
                    _send_json(self, 403, {"ok": False, "error": "Request origin not allowed"})
                    return False
            return True

        def do_GET(self) -> None:  # type: ignore[override]
            if not self.trusted_request():
                return
            parsed = urlparse(self.path)
            path = parsed.path

            if path.startswith(ARTICLE_READING_ASSET_PREFIX):
                asset = path.removeprefix(ARTICLE_READING_ASSET_PREFIX)
                if asset in ARTICLE_READING_ASSETS:
                    cache_control = "public, max-age=31536000, immutable" if asset.endswith(".woff2") else "no-cache"
                    _send_file(self, ARTICLE_READING_ASSET_DIR / asset, cache_control=cache_control)
                else:
                    _send_json(self, 404, {"ok": False, "error": "Article reading asset not found"})
                return

            if path == "/resume":
                location = app.resume_location()
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", location)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if path == "/api/export-markdown":
                try:
                    rel_path = _get_query_path(parsed)
                    markdown_bytes, filename = app.api_export_markdown(rel_path)
                    _send_markdown_download(self, filename=filename, data=markdown_bytes)
                except ApiError as exc:
                    _send_json(self, exc.status, {"ok": False, "error": exc.message})
                except Exception as exc:
                    _send_json(self, 500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/export-pdf":
                try:
                    rel_path = _get_query_path(parsed)
                    pdf_bytes, filename = app.api_export_pdf(rel_path)
                    _send_pdf(self, filename=filename, data=pdf_bytes)
                except ApiError as exc:
                    _send_json(self, exc.status, {"ok": False, "error": exc.message})
                except Exception as exc:
                    _send_json(self, 500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/highlights":
                try:
                    rel_path = _get_query_path(parsed)
                    payload = app.api_get_highlights(rel_path)
                    _send_json(self, 200, payload)
                except ApiError as exc:
                    _send_json(self, exc.status, {"ok": False, "error": exc.message})
                except Exception as exc:
                    _send_json(self, 500, {"ok": False, "error": str(exc)})
                return

            if path == "/api/reading-position":
                try:
                    rel_path = _get_query_path(parsed)
                    payload = app.api_get_reading_position(rel_path)
                    _send_json(self, 200, payload, cache_control="no-store")
                except ApiError as exc:
                    _send_json(
                        self,
                        exc.status,
                        {"ok": False, "error": exc.message},
                        cache_control="no-store",
                    )
                except Exception as exc:
                    _send_json(
                        self,
                        500,
                        {"ok": False, "error": str(exc)},
                        cache_control="no-store",
                    )
                return

            if path == "/api/pdf-page":
                try:
                    rel_path = _get_query_path(parsed)
                    normalized = app._normalize_rel_path_or_400(rel_path)
                    abs_path = app._require_existing_library_file(normalized)
                    if abs_path.suffix.lower() != ".pdf":
                        raise ApiError(400, "Path must be a PDF")
                    query = parse_qs(parsed.query)
                    page_value = query.get("page", ["1"])[0]
                    try:
                        page_number = int(page_value)
                    except (TypeError, ValueError):
                        raise ApiError(400, "Query parameter 'page' must be an integer")
                    data = _render_pdf_page_png(abs_path, page_number)
                    _send_bytes(self, data, "image/png")
                except ApiError as exc:
                    _send_json(self, exc.status, {"ok": False, "error": exc.message})
                except Exception as exc:
                    _send_json(self, 500, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/"):
                _send_json(
                    self,
                    405,
                    {
                        "ok": False,
                        "error": (
                            "Use POST for API endpoints "
                            "(except /api/highlights, /api/reading-position, "
                            "/api/export-pdf and /api/export-markdown)"
                        ),
                    },
                )
                return

            pdf_view_target = _resolve_pdf_view_path(app, path)
            if pdf_view_target is not None:
                rel_path, abs_path = pdf_view_target
                if not abs_path.is_file():
                    _send_json(self, 404, {"ok": False, "error": "PDF not found"})
                    return
                payload = _pdf_viewer_html(
                    rel_path=rel_path,
                    pdf_path=abs_path,
                    stage=app.path_stage(rel_path),
                    page_count=_pdf_page_count(abs_path),
                )
                _send_resumable_html(self, payload)
                return

            raw_target = resolve_raw_path(app.base_dir, path)
            if raw_target is not None:
                if raw_target.is_file():
                    if raw_target.suffix.lower() in (".html", ".htm"):
                        rel_path = rel_path_from_abs(app.base_dir, raw_target)
                        _send_overlay_html(self, app, raw_target, rel_path)
                    else:
                        _send_file(self, raw_target)
                    return
                if raw_target.is_dir():
                    self.send_response(302)
                    self.send_header("Location", _browse_index_url_for_raw_library_path(path))
                    self.end_headers()
                    return
                _send_json(self, 404, {"ok": False, "error": "Raw file not found"})
                return

            if path in ("/browse", "/reading", "/done"):
                self.send_response(302)
                self.send_header("Location", path + "/")
                self.end_headers()
                return

            if path == "/read" or path.startswith("/read/"):
                _send_json(self, 404, {"ok": False, "error": "Not found"})
                return

            site_file = app.resolve_site_file(path)
            if site_file and site_file.is_file():
                if _is_resume_index_path(path) and site_file.name == "index.html":
                    _send_resumable_html(self, site_file.read_bytes())
                else:
                    cache_control = "no-store" if site_file.name == "history-index.json" else None
                    _send_file(self, site_file, cache_control=cache_control)
                return

            _send_json(self, 404, {"ok": False, "error": "Not found"})

        def do_POST(self) -> None:  # type: ignore[override]
            if not self.trusted_request(write=True):
                return
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                _send_json(self, 404, {"ok": False, "error": "Unknown endpoint"})
                return

            action = parsed.path[len("/api/") :]
            if action == "highlights":
                _send_json(self, 405, {"ok": False, "error": "Use GET/PUT for /api/highlights"})
                return
            if action == "reading-position":
                _send_json(self, 405, {"ok": False, "error": "Use GET/PUT for /api/reading-position"})
                return
            try:
                payload = _parse_json_body(self)
                data = app.handle_api(action, payload)
                _send_json(self, 200, {"ok": True, "data": data})
            except ApiError as exc:
                _send_json(self, exc.status, {"ok": False, "error": exc.message})
            except Exception as exc:
                _send_json(self, 500, {"ok": False, "error": str(exc)})

        def do_PUT(self) -> None:  # type: ignore[override]
            if not self.trusted_request(write=True):
                return
            parsed = urlparse(self.path)
            if parsed.path not in {"/api/highlights", "/api/reading-position"}:
                _send_json(self, 404, {"ok": False, "error": "Unknown endpoint"})
                return

            try:
                rel_path = _get_query_path(parsed)
                payload = _parse_json_body(self)
                if parsed.path == "/api/highlights":
                    data = app.api_put_highlights(rel_path, payload)
                else:
                    data = app.api_put_reading_position(rel_path, payload)
                cache_control = "no-store" if parsed.path == "/api/reading-position" else None
                _send_json(self, 200, data, cache_control=cache_control)
            except ApiError as exc:
                cache_control = "no-store" if parsed.path == "/api/reading-position" else None
                _send_json(
                    self,
                    exc.status,
                    {"ok": False, "error": exc.message},
                    cache_control=cache_control,
                )
            except Exception as exc:
                cache_control = "no-store" if parsed.path == "/api/reading-position" else None
                _send_json(
                    self,
                    500,
                    {"ok": False, "error": str(exc)},
                    cache_control=cache_control,
                )

        def log_message(self, format: str, *args: object) -> None:  # type: ignore[override]
            return

    return DocflowHandler


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run local docflow intranet server.")
    parser.add_argument("--base-dir", help="BASE_DIR with Incoming/Posts/Tweets/... and _site/")
    parser.add_argument("--host", default=os.getenv("DOCFLOW_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("DOCFLOW_PORT", "8080")))
    parser.add_argument("--public-origin", default=os.getenv("DOCFLOW_PUBLIC_ORIGIN", ""),
                        help="Trusted public HTTP(S) origin used by the private reverse proxy.")
    parser.set_defaults(rebuild_on_start=False)
    parser.add_argument(
        "--rebuild-on-start",
        dest="rebuild_on_start",
        action="store_true",
        help="Rebuild browse/reading/done static pages before serving.",
    )
    parser.add_argument("--no-rebuild-on-start", dest="rebuild_on_start", action="store_false", help=argparse.SUPPRESS)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    base_dir = resolve_base_dir(args.base_dir)

    app = DocflowApp(base_dir)
    if args.rebuild_on_start:
        app.rebuild()

    handler_cls = make_handler(app, args.public_origin)

    with ThreadingHTTPServer((args.host, args.port), handler_cls) as server:
        print(f"Serving docflow intranet from {base_dir}")
        print(f"URL: http://{args.host}:{args.port}")
        server.serve_forever()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
