"""Integration with the existing pipeline, using synthetic Snipd exports."""

from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from podcast_processor import PodcastProcessor
from snipd_sync import stage_batch
from utils.markdown_utils import split_front_matter


def export(*ids, date="2026-12-13", episode="tao-test", label="URL"):
    headings = "".join(
        f"### [Recorte {n}](https://share.snipd.com/snip/{n}) #nota\n\n"
        f"🎧 1:32:02 - 1:32:32 (30s)\n\nNota {n}\n\n"
        f"#### 📚 Transcript\n\nTranscripción {n}\n\n---\n\n"
        for n in ids
    )
    return (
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
    new.write_text(export("one", "two"))
    assert stage_batch(source, base, stage=True) == 1
    assert ingest(base, "2027") == [md, html]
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
    front = "---\nfrom_snipd: true\nepisode_export_date: 2026-12-13\n---\n\n"
    path.write_text(front + body)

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
    assert "<iframe" not in page
    assert "Created with [Snipd]" not in saved
    assert path.read_text() == front + body
    path.write_text((front + body).replace("2026-12-13", "2026-12-14"))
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


def test_last_month_uses_creation_dates_and_keeps_full_episode(folders):
    from datetime import date
    source, base = folders
    recent = export("old", "new").replace(
        "Nota old", "<!-- snipd-created: 2026-10-25 -->\n\nNota old"
    ).replace("Nota new", "<!-- snipd-created: 2026-12-01T10:59:00Z -->\n\nNota new")
    older = export("third", episode="older").replace(
        "Nota third", "<!-- snipd-created: 2026-11-12 -->\n\nNota third"
    )
    undated = export("no-date", episode="undated")
    (source / "Month.md").write_text(recent + "\n" + older + "\n" + undated)
    assert stage_batch(source, base, stage=True, since=date(2026, 11, 14),
                       through=date(2026, 12, 13)) == 1
    staged = (base / "Incoming" / "snipd-tao-test.md").read_text()
    assert "Nota old" in staged and "Nota new" in staged
    assert "Nota third" not in staged and "Nota no-date" not in staged


def test_daily_job_uses_normal_locked_wrapper(folders):
    import plistlib
    import sys
    from snipd_daily_job import calendar_job
    source, base = folders
    repo = Path(__file__).resolve().parents[1]
    job = plistlib.loads(plistlib.dumps(calendar_job(repo, source, Path(sys.executable), base)))
    assert job["ProgramArguments"] == ["/bin/bash", str(repo / "bin/docflow.sh"),
                                       "--snipd-sync", str(source)]
    assert job["StartCalendarInterval"] == {"Hour": 9, "Minute": 37}
    assert job["EnvironmentVariables"]["PYTHON_BIN"] == sys.executable


def test_mcp_snapshot_matches_importer(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from snipd_mcp_to_markdown import convert
    from snipd_sync import creation_dates, inventory, normalize

    rows = [{
        "episode": {"episode_id": "test-e", "title": "Test episode", "show_title": "Test show",
                    "share_url": "https://share.snipd.com/episode/test-e?account=synthetic",
                    "image_url": "https://example.com/cover.jpg"},
        "snips": [{
            "snip_id": "test-s", "start_seconds": 90, "end_seconds": 99,
            "share_url": "https://share.snipd.com/snip/test-s?account=synthetic",
            "create_ts": "2026-12-12T23:30:00Z", "note": "## A noted heading",
        }],
    }]
    turns = {"test-s": [{"speaker": "Host", "text": "Test transcript."}]}
    zone = ZoneInfo("Europe/Madrid")
    assert convert(rows, turns, tmp_path, zone, "2026-12-12") == (0, 0)
    detail = {"test-e": {"ai_episode_details": {"hosts": [{"name": "Host"}]},
                         "shownotes": "An episode note.", "shownotes_url": "https://example.com/show"}}
    assert convert(rows, turns, tmp_path, zone, details=detail,
                   exported_at=datetime(2026, 12, 13, 9, 37, tzinfo=zone)) == (1, 1)
    text = (tmp_path / "test-e.md").read_text()
    assert inventory(text) == {"test-s"}
    assert creation_dates(text)[0].isoformat() == "2026-12-13"
    assert normalize(text)[0] == "test-e"
    assert "<blockquote><b>Host</b><br/><br/>Test transcript.</blockquote>" in text
    assert "### [01:39] A noted heading" in text
    assert "[🎧 Play snip - 9s (01:30 - 01:39)]" in text
    assert 'width="200" alt="Cover"' in text
    assert "- Owner / Host: Host" in text
    assert "- Export date: 2026-12-13T09:37" in text
    assert "## Show notes\n\n> An episode note." in text
    old_digest = split_front_matter(normalize(text)[1])[0]["podcast_snipd_sync_digest"]
    newer = text.replace("2026-12-13T09:37", "2026-12-14T09:37")
    assert split_front_matter(normalize(newer)[1])[0]["podcast_snipd_sync_digest"] == old_digest
    assert "?account" not in text


def test_daily_refresh_uses_last_snip_and_publishes_in_original_year(folders, monkeypatch):
    from datetime import date, datetime
    import config

    source, base = folders
    monkeypatch.setattr(config, "BASE_DIR", base)
    path = source / "Tao.md"
    path.write_text(
        "---\nfrom_snipd: true\nlast_snip_date: 2026-12-13\n---\n"
        + export("one", "two").replace(
            "- Show: WSF", "- Show: WSF\n- Episode publish date: 2025-03-01"
        )
    )
    assert stage_batch(source, base, since=date(2026, 12, 14)) == 0
    assert stage_batch(source, base, stage=True, since=date(2026, 12, 13),
                       through=date(2026, 12, 14)) == 1
    md, html = ingest(base)
    assert md.parent.name == "Podcasts 2025"
    for item in (md, html):
        assert datetime.fromtimestamp(item.stat().st_mtime).date() == date(2025, 3, 1)
    assert stage_batch(source, base, stage=True, refresh=True) == 0


def test_manual_refresh_keeps_show_notes_and_rejects_smaller_export(folders):
    source, base = folders
    path = source / "Tao.md"
    archived = base / "Podcasts" / "manual.md"
    archived.parent.mkdir()
    archived.write_text(export("old", "other", label="link").replace(
        "## Snips", "## Show notes\n\n> Publisher notes\n\n## Snips"
    ))
    path.write_text(export("one"))
    assert stage_batch(source, base, refresh=True) == 0
    path.write_text(export("one", "two", "three"))
    assert stage_batch(source, base, refresh=True, stage=True) == 1
    staged = (base / "Incoming" / "snipd-tao-test.md").read_text()
    assert "> Publisher notes" in staged and "Nota three" in staged
