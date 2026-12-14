"""Stage copies of complete Snipd Obsidian exports for the podcast pipeline."""

import argparse
from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
from html import escape
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from utils.markdown_utils import split_front_matter, upsert_front_matter
from utils.podcasts import list_podcast_files, snip_episode_id

DIGEST = "podcast_snipd_sync_digest"
METADATA = re.compile(r"(?m)^##[ \t]+Episode metadata[ \t]*$")
SNIPS = re.compile(r"(?m)^##[ \t]+Snips[ \t]*$")
H2 = re.compile(r"(?m)^##[ \t]+")
EPISODE_FIELD = re.compile(
    r"(?m)^-[ \t]+Episode (?:URL|link):[ \t]+"
    r"(?:\[[^\]\n]+\]\()?https://share\.snipd\.com/episode/"
    r"([A-Za-z0-9_-]+)(?:[?#][^\s)]*)?\)?[ \t]*$"
)
SNIP_LINK = re.compile(r"https://share\.snipd\.com/snip/([A-Za-z0-9_-]+)")
SNIP_HEADING = re.compile(r"(?m)^###[ \t]+")
SHOW_NOTES = re.compile(r"(?m)^## Show notes[ \t]*$")


def block_after(text, heading):
    match = heading.search(text)
    if not match:
        return ""
    start = match.end()
    next_heading = H2.search(text, start)
    return text[start:next_heading.start() if next_heading else len(text)]


def inventory(text):
    section = block_after(text, SNIPS)
    headings = len(SNIP_HEADING.findall(section))
    links = set(SNIP_LINK.findall(section))
    if headings and headings == len(links):
        return links
    return set()


PLUGIN_HEADING = re.compile(
    r"(?m)^### (?P<star>[^\[\n]*)\[(?P<title>[^\n]+)\]"
    r"\((?P<link>https://share\.snipd\.com/snip/[^\s)]+)\)"
    r"(?P<tags>[^\n]*)\n(?:[ \t]*\n)*"
    r"🎧[ \t]+(?P<start>\d+(?::\d{2}){1,2})[ \t]+-[ \t]+"
    r"(?P<end>\d+(?::\d{2}){1,2})(?:[ \t]+\([^\n]*?\))?[ \t]*$"
)
PLUGIN_PLAYER = re.compile(
    r'(?m)^<iframe\b(?=[^>]*\bsrc="https://share\.snipd\.com/embed/[^"\s]+/snip/[^"\s]+")'
    r'[^>]*>\s*</iframe>[ \t]*\n(?:[ \t]*\n)*'
)
PLUGIN_COVER = re.compile(r"(?m)^!\[Cover\]\(([^\n]+)\)[ \t]*$")
PLUGIN_SIGNATURE = re.compile(r"(?m)^Created with \[Snipd\]\(https://www\.snipd\.com\)[^\n]*\n?")
PLUGIN_TRANSCRIPT = re.compile(
    r"(^#### 📚 Transcript[ \t]*\n)(.*?)(?=^#{1,4} |^---[ \t]*$|\Z)",
    re.MULTILINE | re.DOTALL,
)
PLUGIN_SPEAKER = re.compile(r"(?m)^\*\*([^*\n]+):\*\*[ \t]+([^\n]+)$")


def seconds(stamp: str) -> int:
    total = 0
    for part in stamp.split(":"):
        total = total * 60 + int(part)
    return total


def plugin_heading(match):
    title = f"{match['star']}{match['title']}".strip()
    tags = match["tags"].strip()
    extra = f"{tags}\n\n" if tags else ""
    start, end = match["start"], match["end"]
    duration = max(0, seconds(end) - seconds(start))
    span = f"{duration // 60}min" if duration >= 60 else f"{duration}s"
    link = match["link"].split("?", 1)[0].split("#", 1)[0]
    return (
        f"### [{end}] {title}\n\n"
        f"[🎧 Play snip - {span} ({start} - {end})]({link})\n\n{extra}"
    )


def plugin_cover(match: re.Match[str]) -> str:
    url = match[1]
    try:
        parts = urlsplit(url)
    except ValueError:
        return match[0]
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        return match[0]
    if re.search(r'[\s<>"\x00-\x1f]', url):
        return match[0]
    return f'<img src="{escape(url, quote=True)}" width="200" alt="Cover" />'


def plugin_transcript(match: re.Match[str]) -> str:
    def format_turn(turn: re.Match[str]) -> str:
        return f"<blockquote><b>{escape(turn[1])}</b>\n\n{escape(turn[2])}</blockquote>\n"

    return match[1] + PLUGIN_SPEAKER.sub(format_turn, match[2])


def normalize(text: str) -> tuple[str, str] | None:
    """Convert one Snipd Official note body into Docflow Markdown."""
    headers = list(METADATA.finditer(text))
    sections = list(SNIPS.finditer(text))
    if len(headers) != 1 or len(sections) != 1 or headers[0].start() > sections[0].start():
        return None
    metadata = block_after(text, METADATA)
    matches = EPISODE_FIELD.findall(metadata)
    ids = inventory(text)
    if len(matches) != 1 or not ids:
        return None
    episode_id = matches[0]
    field = f"- Episode link: [open in Snipd](https://share.snipd.com/episode/{episode_id})"
    start = headers[0].end()
    header = text[:start]
    offset = sections[0].end() - start - len(metadata)
    rest = text[start + len(metadata):]
    metadata = EPISODE_FIELD.sub(field, metadata)
    # Keep the existing digest independent of the plugin's export date.
    stable = re.sub(r"(?m)^-[ \t]+Export date:[^\n]*\n?", "", metadata)
    digest = sha256((header + stable + rest).encode()).hexdigest()

    snips = block_after(rest, SNIPS)
    converted, count = PLUGIN_HEADING.subn(plugin_heading, snips)
    if count != len(ids):
        return None
    converted = PLUGIN_PLAYER.sub("", converted)
    converted = PLUGIN_SIGNATURE.sub("", converted)
    converted = PLUGIN_TRANSCRIPT.sub(plugin_transcript, converted)
    converted = re.sub(r"(?m)^[ \t]*---[ \t]*\n?", "", converted)
    prefix = PLUGIN_COVER.sub(plugin_cover, header) + metadata + rest[:offset]
    body = prefix + converted + rest[offset + len(snips):]
    return episode_id, upsert_front_matter(body, {"source": "podcast", DIGEST: digest})


def markdown(root):
    for path in sorted(root.rglob("*.md")):
        if path.is_file() and not path.is_symlink() and not any(
            part.startswith(".") for part in path.relative_to(root).parts
        ):
            yield path


def by_episode(root: Path, candidates: set[str]) -> dict[str, list[str]]:
    """Read only matching exports into memory, keeping duplicate IDs visible."""
    index = defaultdict(list)
    for path in markdown(root):
        text = path.read_text(encoding="utf-8")
        episode_id = snip_episode_id(text)
        if episode_id in candidates:
            index[episode_id].append(text)
    return index


def update_episode(old: str, new: str, name: str) -> str | None:
    """Preserve show notes and reject updates that would lose archived snips."""
    previous = split_front_matter(old)[0].get(DIGEST)
    if previous == split_front_matter(new)[0][DIGEST]:
        return None
    old_ids, new_ids = inventory(old), inventory(new)
    # Earlier phone exports used different share IDs. Only replace them
    # when the episode has gained snips.
    if not previous and len(old_ids) == len(new_ids):
        return None
    if not old_ids or len(old_ids) > len(new_ids) or (previous and not old_ids <= new_ids):
        print(f"Review (would remove existing snips): {name}")
        return None
    notes = block_after(old, SHOW_NOTES)
    if notes.strip() and not SHOW_NOTES.search(new):
        pos = SNIPS.search(new).start()
        new = new[:pos] + "## Show notes" + notes + "\n" + new[pos:]
    return new


def stage_batch(source: Path, base: Path, *, stage=False, since=None, through=None):
    """Preview or stage a batch; caller must hold Docflow's lock when staging."""
    source = source.expanduser().resolve(strict=True)
    base = base.expanduser().resolve(strict=True)
    incoming = (base / "Incoming").resolve()
    library = (base / "Podcasts").resolve()
    if not source.is_dir() or not base.is_dir() or any(
        p == source or p in source.parents or source in p.parents
        for p in (incoming, library)
    ):
        raise ValueError("Use an Obsidian source outside Docflow Incoming and Podcasts.")

    candidates = defaultdict(list)
    stop = through or date.today()
    for path in markdown(source):
        meta, body = split_front_matter(path.read_text(encoding="utf-8"))
        if meta.get("from_snipd") != "true" or meta.get("podcast_content_type") == "transcript":
            continue
        if since is not None:
            try:
                last_snip = date.fromisoformat(meta.get("last_snip_date", ""))
            except ValueError:
                print(f"Review (invalid last snip date): {path.name}")
                continue
            if not since <= last_snip <= stop:
                continue
        entry = normalize(body)
        if not entry:
            print(f"Review (invalid episode or snips): {path.name}")
            continue
        episode_id, normalized = entry
        candidates[episode_id].append((path, normalized))

    if not candidates:
        return 0
    ids = set(candidates)
    archived = by_episode(library, ids)
    queued = {
        snip_episode_id(path.read_text(encoding="utf-8"))
        for path in list_podcast_files(incoming)
    }
    ready = []
    for episode_id, exports in sorted(candidates.items()):
        if len(exports) != 1 or len(archived[episode_id]) > 1:
            print(f"Review (ambiguous episode): {episode_id}")
            continue
        path, text = exports[0]
        if episode_id in queued:
            print(f"Already in Incoming: {path.name}")
            continue
        if archived[episode_id]:
            text = update_episode(archived[episode_id][0], text, path.name)
            if text is None:
                continue
        target = incoming / f"snipd-{episode_id}.md"
        if os.path.lexists(target) or os.path.lexists(target.with_suffix(".html")):
            print(f"Review (Incoming path already exists): {target.name}")
            continue
        ready.append((path, target, text))

    for path, target, text in ready:
        print(f"{'Staging' if stage else 'Would stage'}: {path.name} ({target.stem})")
        if stage:
            incoming.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=incoming, delete=False) as handle:
                temp = Path(handle.name)
                try:
                    handle.write(text)
                    handle.flush()
                    # Publish atomically and fail rather than overwrite any existing item.
                    os.link(temp, target)
                finally:
                    temp.unlink()
    return len(ready)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--last-days", type=int, help="Include episodes with a dated snip in the last N calendar days.")
    parser.add_argument("--stage", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    from config import BASE_DIR
    if args.last_days is not None and not 1 <= args.last_days <= 3650:
        parser.error("--last-days must be between 1 and 3650")
    today = date.today()
    since = today - timedelta(days=args.last_days - 1) if args.last_days else None
    count = stage_batch(
        args.source, BASE_DIR, stage=args.stage,
        since=since, through=today,
    )
    print(f"{count} export(s) {'staged' if args.stage else 'ready'}.")


if __name__ == "__main__":
    main()
