"""Convert a local snapshot of Snipd MCP results to Docflow's import format.

This command does not authenticate, fetch data, or write to the Docflow archive.
Pass complete, paginated snips_list results for each episode to synchronize.
"""
import argparse
from datetime import datetime
from html import escape
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


def single_line(text):
    return " ".join((text or "").split())


def timestamp(seconds):
    seconds = max(0, int(seconds))
    minutes, remainder = divmod(seconds, 60)
    if minutes >= 60:
        return f"{minutes // 60}:{minutes % 60:02}:{remainder:02}"
    return f"{minutes:02}:{remainder:02}"


def duration_label(start, end):
    seconds = max(0, int(end - start))
    if seconds >= 60:
        return f"{seconds // 60}min"
    return f"{seconds}s"


def safe_http_url(value):
    if not isinstance(value, str) or re.search(r'[\s<>"\x00-\x1f]', value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password:
            return value
    except ValueError:
        pass
    return None


def quote_lines(text):
    return ["> " + escape(line, quote=False) if line else ">" for line in text.splitlines()]


def transcript_turn(speaker: str, text: str) -> str:
    label = f"<b>{escape(speaker)}</b><br/><br/>" if speaker else ""
    return f"<blockquote>{label}{escape(text)}</blockquote>"


def timestamp_local(value, zone):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Snip creation timestamps must include an offset.")
    return dt.astimezone(zone)


def safe_note(text):
    # Avoid mistaking headings from a user's note for export delimiters.
    text = re.sub(r"(?m)^[ \t]{0,3}#{1,6}[ \t]+", "##### ", text or "")
    text = re.sub(r"(?m)^[ \t]*<!--[ \t]*snipd-created:", "<!-- note-snipd-created:", text)
    return text.strip()


def convert(groups, transcripts, destination, zone, through=None, *, details=None, exported_at=None):
    destination.mkdir(parents=True, exist_ok=True)
    total = files = 0
    details = details or {}
    for group in groups:
        episode = group["episode"]
        url = (episode.get("share_url") or "").split("?", 1)[0]
        episode_id = episode["episode_id"]
        if not re.fullmatch(r"https://share\.snipd\.com/episode/[A-Za-z0-9_-]+", url or ""):
            raise ValueError("Invalid episode share link.")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", episode_id):
            raise ValueError("Invalid episode ID.")
        title = single_line(episode["title"])
        extra = details.get(episode_id, {})
        ai = extra.get("ai_episode_details") or {}
        hosts = [single_line(host.get("name")) for host in ai.get("hosts", []) if host.get("name")]
        out = [f"# {title}", ""]
        if cover := safe_http_url(episode.get("image_url")):
            out += [f'<img src="{escape(cover, quote=True)}" width="200" alt="Cover" />', ""]
        out += ["## Episode metadata", f"- Episode title: {title}",
                f"- Show: {single_line(episode['show_title'])}"]
        if hosts:
            out.append("- Owner / Host: " + ", ".join(hosts))
        out.append(f"- Episode link: [open in Snipd]({url})")
        if episode.get("publish_ts"):
            out.append(f"- Episode publish date: {episode['publish_ts'][:10]}")
        if shownotes_url := safe_http_url(extra.get("shownotes_url")):
            out.append(f"- Show notes link: [open website](<{shownotes_url}>)")
        if exported_at is not None:
            out.append(f"- Export date: {exported_at.astimezone(zone).isoformat(timespec='minutes')[:16]}")
        if shownotes := extra.get("shownotes"):
            out += ["", "## Show notes", "", *quote_lines(shownotes.strip())]
        out += ["", "## Snips", ""]
        count = 0
        for snip in sorted(group["snips"], key=lambda s: (s["start_seconds"], s["snip_id"])):
            created = timestamp_local(snip["create_ts"], zone)
            if through and created.date().isoformat() > through:
                continue
            link = (snip.get("share_url") or "").split("?", 1)[0]
            if not re.fullmatch(r"https://share\.snipd\.com/snip/[A-Za-z0-9_-]+", link or ""):
                raise ValueError("Invalid snip share link.")
            note = safe_note(snip.get("note"))
            start, end = timestamp(snip["start_seconds"]), timestamp(snip["end_seconds"])
            first = (note.splitlines() or [""])[0].lstrip("# ").strip()
            title_hint = re.sub(r"[\[\]<>]", "", first).strip("*_ ").strip()[:120] or "Snip"
            duration = duration_label(snip["start_seconds"], snip["end_seconds"])
            out += [f"### [{end}] {title_hint}", "",
                    f"[🎧 Play snip - {duration} ({start} - {end})]({link})", ""]
            if note:
                out += [note, ""]
            if snip.get("tags"):
                out += ["Tags: " + ", ".join(map(single_line, snip["tags"])), ""]
            out += [f"<!-- snipd-created: {created.isoformat()} -->", ""]
            turns = transcripts.get(snip["snip_id"])
            if turns:
                out += ["#### 📚 Transcript", ""]
                for turn in turns:
                    speaker = single_line(turn.get("speaker"))
                    line = single_line(turn.get("text"))
                    out.extend([transcript_turn(speaker, line), ""])
                out += [""]
            count += 1
        if not count:
            continue
        target = destination / (episode_id + ".md")
        with NamedTemporaryFile("w", dir=destination, encoding="utf-8", delete=False) as handle:
            handle.write("\n".join(out) + "\n")
        Path(handle.name).replace(target)
        files += 1
        total += count
    return files, total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Grouped episode data as a JSON list.")
    parser.add_argument("destination", type=Path)
    parser.add_argument("--transcripts", type=Path, action="append", default=[])
    parser.add_argument("--episode-details", type=Path, help="Optional JSON array of episode details including show notes and hosts.")
    parser.add_argument("--timezone", default="Europe/Madrid")
    parser.add_argument("--through", help="Optional ISO date for replaying an earlier batch.")
    args = parser.parse_args()
    transcripts = {}
    for path in args.transcripts:
        transcripts.update(json.loads(path.read_text(encoding="utf-8")))
    details = {}
    if args.episode_details:
        details = {row["episode_id"]: row for row in json.loads(args.episode_details.read_text(encoding="utf-8"))}
    zone = ZoneInfo(args.timezone)
    files, snips = convert(json.loads(args.snapshot.read_text(encoding="utf-8")),
                           transcripts, args.destination, zone, args.through,
                           details=details, exported_at=datetime.now(zone))
    print(f"Exported {snips} snips in {files} episode files.")


if __name__ == "__main__":
    main()
