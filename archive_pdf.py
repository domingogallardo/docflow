"""Download and archive one linked PDF under the lock acquired by bin/docflow.sh."""

import argparse
from email.message import EmailMessage
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

import requests

import config as cfg
from capture_queue import valid_url
from path_utils import unique_pair
from utils import ensure_pdf_sidecar_markdown, register_paths, split_front_matter
from utils.site_paths import viewer_url_for_rel_path
from utils.site_state import move_to_reading


def archived_pdf(root: Path, url: str) -> tuple[Path, str] | None:
    for sidecar in root.glob("Pdfs */*.md"):
        pdf = sidecar.with_suffix(".pdf")
        if not pdf.is_file() or pdf.stat().st_size == 0:
            continue
        metadata, _ = split_front_matter(sidecar.read_text(encoding="utf-8", errors="replace"))
        if url in (metadata.get("source_url"), metadata.get("docflow-source-url")):
            return pdf, metadata.get("title") or metadata.get("docflow-title") or pdf.stem
    return None


def download_title(response: requests.Response) -> str:
    message = EmailMessage()
    disposition = response.headers.get("Content-Disposition", "")
    if disposition and "\n" not in disposition and "\r" not in disposition:
        message["Content-Disposition"] = disposition
    name = message.get_filename() or unquote(urlsplit(response.url).path.rsplit("/", 1)[-1])
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return re.sub(r"\.pdf$", "", name, flags=re.IGNORECASE).strip() or "Document"


def download_pdf(response: requests.Response, destination: Path) -> None:
    with destination.open("w+b") as stream:
        for chunk in response.iter_content(chunk_size=64 * 1024):
            stream.write(chunk)
            if stream.tell() >= 1024 and stream.tell() - len(chunk) < 1024:
                stream.seek(0)
                if b"%PDF-" not in stream.read(1024):
                    raise ValueError("The link did not return a PDF. Use the direct download URL.")
                stream.seek(0, 2)
        validate_pdf(stream)


def validate_pdf(stream) -> None:
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    has_header = b"%PDF-" in stream.read(1024)
    stream.seek(max(0, size - 1024))
    if not has_header or not stream.read().rstrip().endswith(b"%%EOF"):
        raise ValueError("The link did not return a complete PDF. Use the direct download URL.")


def archive_pdf(url: str, base_dir: Path, year: int, *, title: str | None = None,
                source_file: Path | None = None, reading: bool = False, existing_only: bool = False) -> dict[str, str]:
    try:
        url = valid_url(url)
        if any(ord(char) < 32 or char in '<>"' for char in url):
            raise ValueError
    except ValueError:
        raise ValueError("Provide one valid HTTP(S) PDF URL without embedded credentials.") from None

    root = base_dir / "Pdfs"
    previous = archived_pdf(root, url)
    if existing_only and not previous:
        raise ValueError("The archived PDF could not be found.")
    if previous:
        pdf, saved_title = previous
        status = "already_archived"
    else:
        with TemporaryDirectory(prefix=".docflow-pdf-", dir=base_dir) as temporary:
            staged = Path(temporary) / "download.pdf"
            saved_title = " ".join((title or "").split())
            if source_file is None:
                with requests.get(url, stream=True, timeout=(10, 25)) as response:
                    response.raise_for_status()
                    if not saved_title:
                        saved_title = " ".join(download_title(response).split()) or "Document"
                    download_pdf(response, staged)
            else:
                if source_file.suffix.lower() != ".pdf":
                    raise ValueError("The library document must be a PDF file.")
                shutil.copyfile(source_file, staged)
                with staged.open("rb") as stream:
                    validate_pdf(stream)
                saved_title = saved_title or source_file.stem

            directory = root / f"Pdfs {year}"
            directory.mkdir(parents=True, exist_ok=True)
            stem = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "-", saved_title).strip(" .")
            stem = stem.encode()[:180].decode(errors="ignore").rstrip(" .") or "Document"
            if stem.lower().endswith(".pdf"):
                stem = stem[:-4].rstrip(" .") or "Document"
            pdf, sidecar = unique_pair(directory / f"{stem}.pdf", directory / f"{stem}.md")
            try:
                ensure_pdf_sidecar_markdown(pdf, base_dir=base_dir, title=saved_title, source_url=url)
                staged.rename(pdf)
            except BaseException:
                if not pdf.exists():
                    sidecar.unlink(missing_ok=True)
                raise
        history = base_dir / "Incoming/processed_history.txt"
        history.parent.mkdir(parents=True, exist_ok=True)
        register_paths([pdf], base_dir=base_dir, historial_path=history)
        status = "archived"

    rel_path = pdf.relative_to(base_dir).as_posix()
    result = {"status": status, "title": saved_title, "pdf_path": viewer_url_for_rel_path(rel_path)}
    if reading:
        move_to_reading(base_dir, rel_path)
        result["stage"] = "reading"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--title")
    parser.add_argument("--year", type=int)
    parser.add_argument("--source-file", type=Path)
    parser.add_argument("--reading", action="store_true")
    parser.add_argument("--existing-only", action="store_true")
    args = parser.parse_args()
    try:
        result = archive_pdf(args.url, cfg.BASE_DIR, args.year or cfg.get_default_year(), title=args.title,
                             source_file=args.source_file, reading=args.reading, existing_only=args.existing_only)
    except requests.RequestException:
        result = {"status": "failed", "message": "Docflow could not download the PDF from this URL."}
    except ValueError as exc:
        result = {"status": "failed", "message": str(exc)}
    except OSError:
        result = {"status": "failed", "message": "Docflow could not save the PDF or its metadata."}
    print("DOCFLOW_PDF_RESULT " + json.dumps(result))
    if result["status"] == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
