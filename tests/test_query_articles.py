"""Read-only MCP search and article queries against canonical Docflow state."""

import json

import pytest

from query_articles import read_article, search_articles
from utils.reading_position_store import save_reading_position_for_path
from utils.site_paths import PathValidationError, raw_url_for_rel_path, viewer_url_for_rel_path
from utils.site_state import set_done_path, set_reading_path


ORIGIN = "https://test-host.example.ts.net"


def entry(base, title, *, summary="", year=2026, metadata="", body="Article text."):
    rel_path = f"Posts/Posts {year}/{title}.html"
    html = base / rel_path
    html.parent.mkdir(parents=True, exist_ok=True)
    html.write_text("<html>Article</html>")
    html.with_suffix(".md").write_text(f"---\ntitle: {title}\n{metadata}---\n{body}")
    return {"category": "posts", "folder": f"Posts {year}", "stem": title,
            "href": raw_url_for_rel_path(rel_path), "summary": summary}, rel_path


def write_index(base, entries):
    target = base / "_site/search-index.json"
    target.parent.mkdir(parents=True)
    target.write_text(json.dumps({"entries": entries}))


def test_search_ranks_title_phrase_then_title_words_then_summary_and_enriches(tmp_path):
    summary, summary_rel = entry(tmp_path, "Vivienda interior", summary="Plan en Alicante")
    words, words_rel = entry(tmp_path, "Vivienda y futuro de Alicante")
    phrase, phrase_rel = entry(
        tmp_path, "Viviénda Alicante #2", metadata="docflow_ingested_at: 2026-03-01T10:00:00Z\n"
        "docflow_last_read: 2026-04-04T10:00:00Z\n",
    )
    old, _ = entry(tmp_path, "Vivienda Alicante", year=2025)
    foreign = {**phrase, "category": "pdfs"}
    write_index(tmp_path, [summary, foreign, words, old, phrase])
    set_done_path(tmp_path, phrase_rel)
    set_reading_path(tmp_path, words_rel)
    save_reading_position_for_path(tmp_path, phrase_rel, {
        "updated_at": "2026-04-04T13:00:00+02:00", "scroll_y": 200,
    })

    found = search_articles(tmp_path, ORIGIN, consulta="VIVIENDA + alicante", anio=2026)
    items = found["resultados"]
    assert [item["ruta"] for item in items] == [phrase_rel, words_rel, summary_rel]
    assert [item["estado"] for item in items] == ["done", "reading", "browse"]
    assert items[0]["url"] == ORIGIN + phrase["href"]
    assert items[0]["fecha_incorporacion"] == "2026-03-01T10:00:00Z"
    assert items[0]["ultima_lectura"] == "2026-04-04T13:00:00+02:00"
    assert items[1]["ultima_lectura"] is None
    assert items[2]["fecha_incorporacion"] is None
    assert found["hay_mas"] is False

    limited = search_articles(tmp_path, ORIGIN, consulta="vivienda alicante", anio=2026, limite=1)
    assert limited == {"resultados": items[:1], "hay_mas": True}


def test_reads_body_in_segments_from_encoded_tailscale_url_without_saving_a_position(tmp_path):
    body = "X" * 12_000 + "Last segment."
    item, rel_path = entry(tmp_path, "Título #1", body=body)
    result = read_article(tmp_path, ORIGIN, referencia=ORIGIN + item["href"] + "#heading")
    assert result["titulo"] == "Título #1"
    assert result["markdown"] == body[:12_000]
    assert result["siguiente_desde"] == 12_000
    last = read_article(tmp_path, ORIGIN, referencia=rel_path, desde=result["siguiente_desde"])
    assert last["markdown"] == "Last segment."
    assert last["siguiente_desde"] is None
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize("reference", [
    "/pdfs/raw/file.html", "/posts/raw/../../private.html", "Posts/../../private.html",
    "https://elsewhere.example/posts/raw/file.html", "Posts/Posts 2026/private.md",
])
def test_read_rejects_references_outside_archived_articles(tmp_path, reference):
    with pytest.raises(PathValidationError):
        read_article(tmp_path, ORIGIN, referencia=reference)


def test_read_rejects_markdown_symlink_outside_posts(tmp_path):
    _, rel_path = entry(tmp_path, "Article")
    sidecar = (tmp_path / rel_path).with_suffix(".md")
    private = tmp_path / "private.md"
    private.write_text("private")
    sidecar.unlink()
    sidecar.symlink_to(private)
    with pytest.raises(PathValidationError):
        read_article(tmp_path, ORIGIN, referencia=rel_path)


def test_search_document_categories_and_pdf_viewer(tmp_path):
    post, post_rel = entry(tmp_path, "Alicante")
    podcast_rel = "Podcasts/Podcasts 2026/Urbanismo.html"
    pdf_rel = "Pdfs/Pdfs 2026/Plan Alicante.pdf"
    old_pdf_rel = "Pdfs/Pdfs 2025/Plan Alicante.pdf"

    entries = [post]
    for category, folder, rel, title, summary in (
        ("podcasts", "Podcasts 2026", podcast_rel, "Urbanismo", "Alicante"),
        ("pdfs", "Pdfs 2026", pdf_rel, "Plan Alicante", ""),
        ("pdfs", "Pdfs 2025", old_pdf_rel, "Plan Alicante", ""),
    ):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Document")
        path.with_suffix(".md").write_text("---\ndocflow_ingested_at: 2026-03-01T10:00:00Z\n---\n")
        entries.append({
            "category": category, "folder": folder, "stem": title,
            "href": viewer_url_for_rel_path(rel), "summary": summary,
        })
    write_index(tmp_path, entries)
    set_reading_path(tmp_path, pdf_rel)

    def search(tipo):
        return search_articles(tmp_path, ORIGIN, consulta="Alicante", tipo=tipo, anio=2026)["resultados"]

    assert [item["ruta"] for item in search("articulos")] == [post_rel]
    assert [item["ruta"] for item in search("podcasts")] == [podcast_rel]
    pdf = search("pdf")[0]
    assert pdf["ruta"] == pdf_rel
    assert pdf["url"] == ORIGIN + viewer_url_for_rel_path(pdf_rel)
    assert pdf["estado"] == "reading"
    assert pdf["fecha_incorporacion"] == "2026-03-01T10:00:00Z"
    assert [item["tipo"] for item in search("todos")] == ["articulos", "pdf", "podcasts"]
    with pytest.raises(ValueError, match="Choose"):
        search("tweets")
