"""Integration with the existing pipeline, using synthetic Snipd exports."""

from datetime import date, datetime
import os

import pytest
from bs4 import BeautifulSoup

from podcast_processor import PodcastProcessor
from snipd_sync import stage_batch
from utils.markdown_utils import split_front_matter


def export(*ids, date="2026-12-13", episode="tao-test", label="URL", last="2026-12-13"):
    headings = "".join(
        f"### [Recorte {n}](https://share.snipd.com/snip/{n}) #nota\n\n"
        f"🎧 1:32:02 - 1:32:32 (30s)\n\nNota {n}\n\n"
        f"#### 📚 Transcript\n\nTranscripción {n}\n\n---\n\n"
        for n in ids
    )
    return (
        f"---\nfrom_snipd: true\nlast_snip_date: {last}\nepisode_export_date: {date}\n---\n"
        "# Tao (synthetic)\n\n## Episode metadata\n"
        "- Episode title: Tao (synthetic)\n- Show: WSF\n"
        f"- Episode {label}: [Open in Snipd](https://share.snipd.com/episode/{episode})\n"
        f"- Export date: {date}\n\n## Snips\n\n{headings}"
    )


@pytest.fixture
def folders(tmp_path):
    base = tmp_path / "docflow"
    base.mkdir()
    source = tmp_path / "obsidian"
    source.mkdir()
    return source, base


def ingest(base, year="2026"):
    return PodcastProcessor(
        base / "Incoming", base / "Podcasts" / f"Podcasts {year}"
    ).process_podcasts()


def test_preview_does_not_write(folders):
    source, base = folders
    text = export("one")
    p = source / "Tao.md"
    p.write_text(text)
    assert stage_batch(source, base) == 1
    assert not list(base.iterdir())
    assert p.read_text() == text


def test_repeated_sync_and_growing_episode_preserve_identity(folders, monkeypatch):
    import config
    source, base = folders
    monkeypatch.setattr(config, "BASE_DIR", base)
    new = source / "Tao.md"
    new.write_text(export("one"))
    assert stage_batch(source, base, stage=True) == 1
    assert stage_batch(source, base, stage=True) == 0
    md, html = ingest(base)
    assert "Transcripción one" in html.read_text()
    assert "https://share.snipd.com/snip/one" in html.read_text()
    assert "[1:32:32] Recorte one" in md.read_text()
    assert "[🎧 Play snip - 30s (1:32:02 - 1:32:32)]" in md.read_text()
    doc_id = split_front_matter(md.read_text())[0]["docflow_id"]
    new.write_text(export("one", date="2026-12-14"))
    assert stage_batch(source, base, stage=True) == 0
    for item in (md, html):
        old_timestamp = datetime(2025, 1, 1).timestamp()
        os.utime(item, (old_timestamp, old_timestamp))
    new.write_text(export("one", "two"))
    assert stage_batch(source, base, stage=True) == 1
    assert ingest(base, "2027") == [md, html]
    assert all(datetime.fromtimestamp(item.stat().st_mtime).date() == date.today()
               for item in (md, html))
    assert split_front_matter(md.read_text())[0]["docflow_id"] == doc_id
    assert "Nota two" in md.read_text()
    assert len(list((base / "Podcasts").rglob("*.md"))) == 1
    new.write_text(export("two"))
    assert stage_batch(source, base, stage=True) == 0
    assert "Nota one" in md.read_text()
    assert new.read_text() == export("two")


def test_obsidian_layout_matches_existing_podcasts(folders, monkeypatch):
    import config

    source, base = folders
    monkeypatch.setattr(config, "BASE_DIR", base)
    path = source / "Tao.md"
    body = export("one").replace(
        "## Episode metadata", "![Cover](https://example.com/cover.jpg)\n\n## Episode metadata"
    ).replace(
        "Nota one",
        '<iframe\n src="https://share.snipd.com/embed/v1/snip/one"\n></iframe>\n\nNota one',
    ).replace("Transcripción one", "**Host:** Texto y <cita>.\n**Guest:** Respuesta.")
    body += "Created with [Snipd](https://www.snipd.com) | Highlight & Take Notes from Podcasts\n"
    path.write_text(body)

    assert stage_batch(source, base, stage=True) == 1
    md, html = ingest(base)
    saved = md.read_text()
    page = html.read_text()
    assert "from_snipd" not in split_front_matter(saved)[0]
    assert BeautifulSoup(page, "html.parser").find("img", alt="Cover", width="200")
    assert "[🎧 Play snip - 30s (1:32:02 - 1:32:32)]" in saved
    assert "(#snip-01-" in saved
    assert "Nota one" in page
    assert "<blockquote><b>Host</b>" in page
    assert "Texto y &lt;cita&gt;." in page
    assert "<blockquote><b>Guest</b>" in page
    assert "\n---\n" not in split_front_matter(saved)[1]
    assert "<iframe" not in page
    assert "Created with [Snipd]" not in saved
    assert path.read_text() == body
    path.write_text(body.replace("2026-12-13", "2026-12-14"))
    assert stage_batch(source, base, stage=True) == 0


@pytest.mark.parametrize("label", ["URL", "link"])
def test_does_not_replace_manual_archive(folders, label):
    source, base = folders
    (source / "Tao.md").write_text(export("one"))
    old = base / "Podcasts" / "manual.md"
    old.parent.mkdir()
    old.write_text(export("one", "two", label=label))
    assert stage_batch(source, base, stage=True) == 0
    assert not (base / "Incoming").exists()
    assert "Nota two" in old.read_text()


def test_skips_ambiguous_and_missing_ids(folders):
    source, base = folders
    (source / "A.md").write_text(export("one"))
    (source / "B.md").write_text(export("two"))
    (source / "C.md").write_text(export("one").replace("share.snipd.com/episode/", "youtube.com/watch?v="))
    assert stage_batch(source, base, stage=True) == 0
    assert not (base / "Incoming").exists()


def test_rejects_source_inside_destination(folders):
    _, base = folders
    bad = base / "Incoming" / "Snipd"
    bad.mkdir(parents=True)
    with pytest.raises(ValueError):
        stage_batch(bad, base)


def test_only_single_obsidian_episodes_are_accepted(folders):
    source, base = folders
    _, plain = split_front_matter(export("one"))
    (source / "manual.md").write_text(plain)
    (source / "combined.md").write_text(export("one") + export("two", episode="second"))
    (source / "partial.md").write_text(export("three", episode="third").replace("🎧", ""))
    assert stage_batch(source, base, stage=True) == 0
    assert not (base / "Incoming").exists()


def test_daily_refresh_uses_last_snip_and_archives_by_download_date(folders, monkeypatch):
    import config

    source, base = folders
    monkeypatch.setattr(config, "BASE_DIR", base)
    path = source / "Tao.md"
    path.write_text(export("one", "two").replace(
        "- Show: WSF", "- Show: WSF\n- Episode publish date: 2025-03-01"
    ))
    for day in ("2026-12-12", "2026-12-15", "invalid"):
        (source / f"{day}.md").write_text(export("skip", episode=day, last=day))
    assert stage_batch(source, base, since=date(2026, 12, 14), through=date(2026, 12, 14)) == 0
    assert stage_batch(source, base, stage=True, since=date(2026, 12, 13),
                       through=date(2026, 12, 14)) == 1
    md, html = ingest(base, "2025")
    assert "Nota one" in md.read_text() and "Nota two" in md.read_text()
    assert md.parent.name == f"Podcasts {date.today().year}"
    assert split_front_matter(md.read_text())[0]["podcast_publish_date"] == "2025-03-01"
    for item in (md, html):
        assert datetime.fromtimestamp(item.stat().st_mtime).date() == date.today()
    assert stage_batch(source, base, stage=True, since=date(2026, 12, 13),
                       through=date(2026, 12, 14)) == 0


def test_manual_refresh_keeps_show_notes_and_rejects_smaller_export(folders):
    source, base = folders
    path = source / "Tao.md"
    archived = base / "Podcasts" / "manual.md"
    archived.parent.mkdir()
    _, original = split_front_matter(export("old", "other", label="link"))
    archived.write_text(original.replace(
        "## Snips", "## Show notes\n\n> Publisher notes\n\n## Snips"
    ))
    path.write_text(export("one"))
    assert stage_batch(source, base) == 0
    path.write_text(export("one", "two"))
    assert stage_batch(source, base) == 0
    path.write_text(export("one", "two", "three"))
    assert stage_batch(source, base, stage=True) == 1
    staged = (base / "Incoming" / "snipd-tao-test.md").read_text()
    assert "> Publisher notes" in staged and "Nota three" in staged


def test_synced_note_heading_keeps_one_episode_and_digest(folders, monkeypatch):
    import config

    source, base = folders
    monkeypatch.setattr(config, "BASE_DIR", base)
    path = source / "Tao.md"
    path.write_text(export("one").replace("Nota one", "# Personal note\n\nNota one"))
    assert stage_batch(source, base, stage=True) == 1
    md, html = ingest(base)
    assert "Personal note" in html.read_text()
    assert split_front_matter(md.read_text())[0]["podcast_snipd_sync_digest"]
    assert stage_batch(source, base, stage=True) == 0


def test_manual_copy_in_incoming_does_not_block_synced_episode(folders, monkeypatch):
    import config

    source, base = folders
    monkeypatch.setattr(config, "BASE_DIR", base)
    (source / "Tao.md").write_text(export("one", "two"))
    manual = base / "Incoming" / "manual.md"
    manual.parent.mkdir()
    _, original = split_front_matter(export("one", label="link"))
    manual.write_text(original)
    assert stage_batch(source, base, stage=True) == 1
    md, html = ingest(base)
    assert "Nota two" in md.read_text() and "Nota two" in html.read_text()
    assert manual.read_text() == original
    assert stage_batch(source, base) == 0
