"""Durable requests for importing files from the private ChatGPT library."""

import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
STATE = Path.home() / "Library/Application Support/Docflow Library MCP"
CODEX = Path("/opt/homebrew/bin/codex")


def library_url(value: str) -> str | None:
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme != "https" or parts.netloc != "chatgpt.com":
        return None
    if not re.fullmatch(r"/space/file/libfile[_-][a-zA-Z0-9_-]+/?", parts.path):
        return None
    return "https://chatgpt.com" + parts.path.rstrip("/")


@contextmanager
def database():
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(STATE / "requests.sqlite", timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute('''CREATE TABLE IF NOT EXISTS requests (
        request_id TEXT PRIMARY KEY, url TEXT NOT NULL, kind TEXT NOT NULL,
        title TEXT, status TEXT NOT NULL, result TEXT, file_name TEXT,
        reading INTEGER NOT NULL DEFAULT 0, UNIQUE(url, kind)
    )''')
    try:
        with connection:
            columns = {row[1] for row in connection.execute("PRAGMA table_info(requests)")}
            if not {"file_name", "reading"}.issubset(columns):
                connection.execute("BEGIN IMMEDIATE")
                columns = {row[1] for row in connection.execute("PRAGMA table_info(requests)")}
                if "file_name" not in columns:
                    connection.execute("ALTER TABLE requests ADD COLUMN file_name TEXT")
                if "reading" not in columns:
                    connection.execute("ALTER TABLE requests ADD COLUMN reading INTEGER NOT NULL DEFAULT 0")
            yield connection
    finally:
        connection.close()


@contextmanager
def completion_lock(request_id: str):
    with (STATE / f"{request_id}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def get_request(request_id: str) -> dict:
    with database() as connection:
        row = connection.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
    if row is None:
        return {"status": "not_found", "request_id": request_id}
    result = dict(row)
    result["reading"] = bool(result["reading"])
    details = result.pop("result")
    if details:
        result.update({key: value for key, value in json.loads(details).items() if key != "status"})
    return result


def record_result(request_id: str, result: dict, *, expected: str) -> None:
    with database() as connection:
        connection.execute("UPDATE requests SET status = ?, result = ? WHERE request_id = ? AND status = ?",
                           (result["status"], json.dumps(result), request_id, expected))


def request_import(url: str, kind: str, title: str | None = None,
                   file_name: str | None = None, *, reading: bool = False) -> dict:
    url = library_url(url)
    if url is None or kind not in {"article", "pdf"}:
        return {"status": "failed", "message": "Provide a valid ChatGPT library file URL."}
    if file_name and (Path(file_name).name != file_name or "\0" in file_name):
        return {"status": "failed", "message": "Provide only the library file name, without a path."}
    request_id = uuid4().hex
    with database() as connection:
        inserted = connection.execute(
            "INSERT OR IGNORE INTO requests (request_id, url, kind, title, status, file_name, reading) "
            "VALUES (?, ?, ?, ?, 'queued', ?, ?)",
            (request_id, url, kind, title, file_name, reading),
        ).rowcount
        row = connection.execute("SELECT request_id, status FROM requests WHERE url = ? AND kind = ?", (url, kind)).fetchone()
        request_id = row["request_id"]
        if reading:
            connection.execute("UPDATE requests SET reading = 1 WHERE request_id = ?", (request_id,))
        if not inserted and row["status"] == "archiving":
            with completion_lock(request_id) as available:
                if available:
                    # The receiver stopped before recording the result. The archival
                    # workers deduplicate by the stable library URL on retry.
                    inserted = connection.execute(
                        "UPDATE requests SET status = 'queued', result = NULL WHERE request_id = ? AND status = 'archiving'",
                        (request_id,),
                    ).rowcount
        if not inserted and row["status"] == "failed":
            inserted = connection.execute(
                "UPDATE requests SET status = 'queued', result = NULL, title = ?, file_name = COALESCE(?, file_name) "
                "WHERE request_id = ? AND status = 'failed'",
                (title, file_name, request_id),
            ).rowcount
    if inserted:
        try:
            receiver = (STATE / "receiver").read_text().strip()
            if not re.fullmatch(r"[0-9a-fA-F-]{36}", receiver):
                raise ValueError("Invalid receiver ID")
            environment = os.environ.copy()
            environment.pop("CONTROL_PLANE_API_KEY", None)
            message = (f"Process Docflow library import request {request_id}. Read the current "
                       "docs/library-import.md before following the receiver workflow.")
            subprocess.run([str(CODEX), "queue", "--thread", receiver, "--message", message],
                           cwd=ROOT, env=environment, timeout=30, check=True, capture_output=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            record_result(request_id, {"status": "failed", "message": "Could not queue the Codex receiver."}, expected="queued")
    request = get_request(request_id)
    if reading and request["status"] in {"archived", "already_archived"}:
        return promote_archived_request(request)
    return request


def complete_request(request_id: str, downloaded: Path, filename: str) -> dict:
    request = get_request(request_id)
    if request["status"] != "queued":
        return request
    expected_suffix = ".pdf" if request["kind"] == "pdf" else ".md"
    if Path(filename).name != filename or Path(filename).suffix.lower() != expected_suffix or not downloaded.is_file():
        record_result(request_id, {"status": "failed", "message": f"Expected an original {expected_suffix} file."},
                      expected="queued")
        return get_request(request_id)
    with completion_lock(request_id) as available:
        if available:
            return archive_request(request, downloaded, filename)
    return get_request(request_id)


def archive_request(request: dict, downloaded: Path, filename: str) -> dict:
    request_id = request["request_id"]
    with database() as connection:
        claimed = connection.execute("UPDATE requests SET status = 'archiving', result = NULL WHERE request_id = ? AND status = 'queued'",
                                     (request_id,)).rowcount
    if not claimed:
        return get_request(request_id)
    try:
        with tempfile.TemporaryDirectory(prefix="docflow-library-", dir=STATE) as folder:
            original = Path(folder) / filename
            shutil.copyfile(downloaded, original)
            result = run_request_archive(get_request(request_id), original=original)
    except (OSError, ValueError, subprocess.SubprocessError):
        result = {"status": "failed", "message": "Could not finish the library import."}
    # A Reading request can arrive while a different request for this URL is
    # already running. Check the latest intent and finalize in the same DB transaction.
    with database() as connection:
        connection.execute("BEGIN IMMEDIATE")
        reading = connection.execute("SELECT reading FROM requests WHERE request_id = ?", (request_id,)).fetchone()[0]
        needs_reading = reading and result["status"] in {"archived", "already_archived"} and result.get("stage") != "reading"
        if not needs_reading:
            connection.execute("UPDATE requests SET status = ?, result = ? WHERE request_id = ? AND status = 'archiving'",
                               (result["status"], json.dumps(result), request_id))
    if needs_reading:
        result = run_request_archive(get_request(request_id))
        record_result(request_id, result, expected="archiving")
    return get_request(request_id)


def run_request_archive(request: dict, *, original: Path | None = None) -> dict:
    kind = request["kind"]
    options = [f"--title={request['title']}"] if kind == "pdf" and request["title"] else []
    if request["reading"]:
        options.append("--reading")
    if original is not None:
        options.extend(["--source-file", str(original)])
    else:
        options.append("--existing-only")
    command = ["/bin/bash", str(ROOT / "bin/docflow.sh"), f"--{kind}-url", *options, "--", request["url"]]
    try:
        completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, errors="replace")
        if completed.returncode == 75:
            return {"status": "queued", "message": "Docflow is busy. Retry completion shortly."}
        prefix = f"DOCFLOW_{kind.upper()}_RESULT "
        result = next((json.loads(line[len(prefix):]) for line in reversed(completed.stdout.splitlines())
                       if line.startswith(prefix)), {"status": "failed", "message": "Docflow could not verify the archive."})
        if completed.returncode and result["status"] in {"archived", "already_archived"}:
            result["message"] = "The document is archived, but an intranet index failed to rebuild."
        return result
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"status": "failed", "message": "Could not finish the library import."}


def promote_archived_request(request: dict) -> dict:
    """Apply Reading to an existing receipt without another browser download."""
    request_id = request["request_id"]
    with completion_lock(request_id) as available:
        if not available:
            return {**request, "status": "busy", "message": "A library import is finishing. Retry shortly."}
        result = run_request_archive(request)
        if result["status"] == "queued":
            return {**request, "status": "busy", "message": result["message"]}
        record_result(request_id, result, expected=request["status"])
    return get_request(request_id)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    show = commands.add_parser("show")
    show.add_argument("request_id")
    complete = commands.add_parser("complete")
    complete.add_argument("request_id")
    complete.add_argument("downloaded", type=Path)
    complete.add_argument("filename")
    fail = commands.add_parser("fail")
    fail.add_argument("request_id")
    fail.add_argument("message")
    args = parser.parse_args()
    if args.action == "complete":
        result = complete_request(args.request_id, args.downloaded, args.filename)
    else:
        if args.action == "fail":
            record_result(args.request_id, {"status": "failed", "message": args.message}, expected="queued")
        result = get_request(args.request_id)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
