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

from snipd_mcp_to_markdown import duration_label, safe_http_url, transcript_turn
from utils.markdown_utils import split_front_matter, upsert_front_matter
from utils.podcasts import snip_episode_id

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
H1 = re.compile(r"(?m)^#[ \t]+")
CREATED = re.compile(
    r"(?m)^<!--[ \t]*snipd-created:[ \t]*"
    r"(\d{4}-\d{2}-\d{2})(?:T[^ \t>]+)?[ \t]*-->[ \t]*$"
)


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


def plugin_heading(match):
    title = f"{match['star']}{match['title']}".strip()
    tags = match["tags"].strip()
    extra = f"{tags}\n\n" if tags else ""
    def seconds(stamp):
        return sum(int(part) * 60 ** i for i, part in enumerate(reversed(stamp.split(":"))))

    start, end = match["start"], match["end"]
    span = duration_label(seconds(start), seconds(end))
    link = match["link"].split("?", 1)[0].split("#", 1)[0]
    return (
        f"### [{end}] {title}\n\n"
        f"[🎧 Play snip - {span} ({start} - {end})]({link})\n\n{extra}"
    )


def plugin_cover(match: re.Match[str]) -> str:
    url = safe_http_url(match[1])
    if not url:
        return match[0]
    return f'<img src="{escape(url, quote=True)}" width="200" alt="Cover" />'


def plugin_transcript(match: re.Match[str]) -> str:
    def format_turn(turn: re.Match[str]) -> str:
        return transcript_turn(turn[1], turn[2]) + "\n"

    return match[1] + PLUGIN_SPEAKER.sub(format_turn, match[2])


def normalize(text):
    """Adapt metadata and headings for the existing importer."""
    front, body = split_front_matter(text)
    if front.get("podcast_content_type") == "transcript":
        return None
    # Obsidian properties are redundant with the episode metadata in the body.
    if front.get("from_snipd") == "true":
        text = body
    metadata = block_after(text, METADATA)
    matches = list(EPISODE_FIELD.finditer(metadata))
    if len(matches) != 1 or not inventory(text):
        return None
    match = matches[0]
    episode_id = match[1]
    # Emit the canonical field expected by the existing replacement logic.
    field = f"- Episode link: [open in Snipd](https://share.snipd.com/episode/{episode_id})"
    updated_metadata = metadata[:match.start()] + field + metadata[match.end():]
    start = METADATA.search(text).end()
    text = text[:start] + updated_metadata + text[start + len(metadata):]
    # Export date can change even when no snip did.
    stable_metadata = re.sub(r"(?m)^-[ \t]+Export date:[^\n]*\n?", "", updated_metadata)
    stable = text[:start] + stable_metadata + text[start + len(updated_metadata):]
    digest = sha256(stable.encode("utf-8")).hexdigest()
    snips = block_after(text, SNIPS)
    offset = SNIPS.search(text).end()
    end = offset + len(snips)
    snips, converted = PLUGIN_HEADING.subn(plugin_heading, snips)
    if converted:
        snips = PLUGIN_PLAYER.sub("", snips)
        snips = PLUGIN_SIGNATURE.sub("", snips)
        snips = PLUGIN_TRANSCRIPT.sub(plugin_transcript, snips)
        header = PLUGIN_COVER.sub(plugin_cover, text[:start])
        text = header + text[start:offset] + snips + text[end:]
    return episode_id, upsert_front_matter(text, {"source": "podcast", DIGEST: digest})


def markdown(root):
    for path in sorted(root.rglob("*.md")):
        if path.is_file() and not path.is_symlink() and not any(
            part.startswith(".") for part in path.relative_to(root).parts
        ):
            yield path


def episode_sections(text):
    """Split an export only when each section has a clear episode heading."""
    headings = list(H1.finditer(text))
    if len(headings) <= 1:
        return [text]
    starts = [m.start() for m in headings] + [len(text)]
    sections = [text[start:end] for start, end in zip(starts, starts[1:])]
    if not all(len(METADATA.findall(s)) == len(SNIPS.findall(s)) == 1 for s in sections):
        return []
    return sections


def creation_dates(text):
    section = block_after(text, SNIPS)
    matches = list(SNIP_HEADING.finditer(section))
    starts = [m.start() for m in matches] + [len(section)]
    dates = []
    for start, end in zip(starts, starts[1:]):
        markers = CREATED.findall(section[start:end])
        if len(markers) != 1:
            return []
        try:
            dates.append(date.fromisoformat(markers[0]))
        except ValueError:
            return []
    return dates


def by_episode(root, *, legacy=False):
    index = defaultdict(list)
    for path in markdown(root):
        text = path.read_text(encoding="utf-8")
        episode_id = snip_episode_id(text)
        if legacy and not episode_id:
            # Also recognize a previous import with the Obsidian field name,
            # but never update it automatically.
            meta, _ = split_front_matter(text)
            if meta.get("podcast_content_type") != "transcript" and SNIPS.search(text):
                match = EPISODE_FIELD.search(block_after(text, METADATA))
                if match:
                    episode_id = match[1]
        if episode_id:
            index[episode_id].append((path, text))
    return index


def stage_batch(source: Path, base: Path, *, stage=False, only=None, since=None, through=None, refresh=False):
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
    for path in markdown(source):
        text = path.read_text(encoding="utf-8")
        if not (METADATA.search(text) and SNIPS.search(text)):
            continue
        sections = episode_sections(text)
        if not sections:
            print(f"Review (ambiguous episode boundaries): {path.name}")
            continue
        for section in sections:
            if not (entry := normalize(section)):
                print(f"Review (missing episode link or snip IDs): {path.name}")
                continue
            episode_id, normalized = entry
            if only is not None and episode_id != only:
                continue
            if since is not None:
                last = split_front_matter(section)[0].get("last_snip_date")
                dates = [date.fromisoformat(last)] if last else creation_dates(section)
                if not dates:
                    print(f"Review (missing or unsupported snip creation dates): {path.name}")
                    continue
                stop = through or date.today()
                if not any(since <= day <= stop for day in dates):
                    continue
            # Keep the entire episode if at least one of its snips is recent.
            candidates[episode_id].append((path, normalized))

    if only and only not in candidates:
        print(f"No valid export found for episode: {only}")
        return 0
    if not candidates:
        return 0
    archived, queued = by_episode(library, legacy=True), by_episode(incoming, legacy=True)
    ready = []
    for episode_id, exports in sorted(candidates.items()):
        if len(exports) != 1 or len(archived[episode_id]) > 1:
            print(f"Review (ambiguous episode): {episode_id}")
            continue
        path, text = exports[0]
        if queued[episode_id]:
            print(f"Already in Incoming: {path.name}")
            continue
        if archived[episode_id]:
            _, old = archived[episode_id][0]
            old_meta, _ = split_front_matter(old)
            previous = old_meta.get(DIGEST)
            if previous == split_front_matter(text)[0][DIGEST]:
                continue
            old_ids = inventory(old)
            if not previous:
                if not refresh:
                    print(f"Review (existing manual export): {path.name}")
                    continue
                # Manual share IDs differ from Obsidian's. Older HTML players
                # only recorded the bookmark time, not the clip interval.
                old_section = block_after(old, SNIPS)
                if len(old_ids) == len(inventory(text)):
                    ends = re.compile(r"^### \[([\d:]+)\]", re.MULTILINE)
                    if "[🎧 Play snip" in old_section or sorted(ends.findall(old_section)) == sorted(ends.findall(text)):
                        continue
            if not old_ids or len(old_ids) > len(inventory(text)) or (previous and not old_ids <= inventory(text)):
                print(f"Review (would remove existing snips): {path.name}")
                continue
            if "## Show notes" in old and "## Show notes" not in text:
                notes = block_after(old, re.compile(r"(?m)^## Show notes[ \t]*$"))
                if notes.strip():
                    pos = SNIPS.search(text).start()
                    text = text[:pos] + "## Show notes" + notes + "\n" + text[pos:]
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
    parser.add_argument("--episode-id", help="Limit the batch to one known Snipd episode ID.")
    parser.add_argument("--last-days", type=int, help="Include episodes with a dated snip in the last N calendar days.")
    parser.add_argument("--refresh-archive", action="store_true", help="Update incomplete manual exports and legacy clip timings.")
    parser.add_argument("--stage", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    from config import BASE_DIR
    if args.last_days is not None and not 1 <= args.last_days <= 3650:
        parser.error("--last-days must be between 1 and 3650")
    today = date.today()
    since = today - timedelta(days=args.last_days - 1) if args.last_days else None
    count = stage_batch(
        args.source, BASE_DIR, stage=args.stage, only=args.episode_id,
        since=since, through=today, refresh=args.refresh_archive,
    )
    print(f"{count} export(s) {'staged' if args.stage else 'ready'}.")


if __name__ == "__main__":
    main()
