import json
import os
import shutil
import time
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from utils import build_browse_index
from utils import highlight_store
from utils import site_state
from utils.reading_position_store import save_reading_position_for_path


@pytest.fixture(autouse=True)
def use_test_content_filter_vocab() -> None:
    build_browse_index._set_content_filter_vocab(
        {
            "search_suggestion_stopwords": {"and", "from", "in", "on", "the"},
            "content_filter_stopwords": {
                "article",
                "common",
                "does",
                "generic",
                "local",
                "must",
                "other",
                "shared",
                "signal",
                "topic",
                "unique",
            },
            "search_suggestion_generic_words": {"notes"},
            "content_filter_generic_words": {"context", "summary"},
            "content_filter_generic_single_words": {"real"},
        }
    )


def test_build_browse_site_generates_indexes_and_actions(tmp_path: Path):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 2026"
    posts.mkdir(parents=True)
    html = posts / "doc.html"
    html.write_text("<html><title>Sample Title</title><body>Doc</body></html>", encoding="utf-8")
    md = posts / "doc.md"
    md.write_text(
        "---\n"
        "title: Markdown sibling\n"
        "source_name: Example Source\n"
        "docflow_summary: AI math note about Python and Spain.\n"
        "---\n\n"
        "# Markdown sibling\\n",
        encoding="utf-8",
    )

    pdfs = base / "Pdfs" / "Pdfs 2026"
    pdfs.mkdir(parents=True)
    pdf = pdfs / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    images = base / "Images" / "Images 2026"
    images.mkdir(parents=True)
    image_html = images / "photo.html"
    image_html.write_text("<html><body>Image</body></html>", encoding="utf-8")
    podcasts = base / "Podcasts" / "Podcasts 2026"
    podcasts.mkdir(parents=True)
    podcast_html = podcasts / "episode.html"
    podcast_html.write_text("<html><body>Podcast episode</body></html>", encoding="utf-8")

    stale_incoming = base / "_site" / "browse" / "incoming"
    stale_incoming.mkdir(parents=True)
    (stale_incoming / "index.html").write_text("<p>stale incoming</p>", encoding="utf-8")

    saved_highlights = highlight_store.save_highlights_for_path(
        base,
        "Posts/Posts 2026/doc.html",
        {
            "updated_at": "2026-02-03T10:06:00Z",
            "highlights": [{"id": "h1", "text": "Doc", "created_at": "2026-02-03T10:05:00Z"}],
        },
    )
    save_reading_position_for_path(
        base,
        "Posts/Posts 2026/doc.html",
        {"updated_at": "2026-05-20T10:00:00Z", "scroll_y": 240, "progress": 0.24},
    )
    save_reading_position_for_path(
        base,
        "Pdfs/Pdfs 2026/paper.pdf",
        {"updated_at": "2026-05-21T10:00:00Z", "page": 3, "page_count": 8},
    )

    counts = build_browse_index.build_browse_site(base)

    assert counts["posts"] == 1
    assert counts["pdfs"] == 1
    assert counts["images"] == 1
    assert counts["podcasts"] == 1
    assert "incoming" not in counts

    browse_home = base / "_site" / "browse" / "index.html"
    site_home = base / "_site" / "index.html"
    search_index = base / "_site" / "search-index.json"
    history_index = base / "_site" / "history-index.json"
    posts_root_page = base / "_site" / "browse" / "posts" / "index.html"
    posts_year_page = base / "_site" / "browse" / "posts" / "Posts 2026" / "index.html"
    pdfs_year_page = base / "_site" / "browse" / "pdfs" / "Pdfs 2026" / "index.html"
    images_root_page = base / "_site" / "browse" / "images" / "index.html"
    podcasts_year_page = base / "_site" / "browse" / "podcasts" / "Podcasts 2026" / "index.html"
    assets_js = base / "_site" / "assets" / "actions.js"
    browse_sort_js = base / "_site" / "assets" / "browse-sort.js"

    assert browse_home.exists()
    assert site_home.exists()
    assert search_index.exists()
    assert history_index.exists()
    assert posts_root_page.exists()
    assert posts_year_page.exists()
    assert pdfs_year_page.exists()
    assert images_root_page.exists()
    assert podcasts_year_page.exists()
    assert assets_js.exists()
    assert browse_sort_js.exists()
    assert not stale_incoming.exists()

    assets_content = assets_js.read_text(encoding="utf-8")
    assert "window.addEventListener('pageshow'" in assets_content
    assert "back_forward" in assets_content
    assert "document.querySelector('[data-dg-search-form]')" in assets_content

    browse_sort_content = browse_sort_js.read_text(encoding="utf-8")
    assert "window.addEventListener('pageshow'" in browse_sort_content
    assert "back_forward" in browse_sort_content
    assert "const sortableFiles = sortable.filter" in browse_sort_content
    assert "!href.endsWith('/')" in browse_sort_content
    assert "ul.dg-index, ul.dg-done-list, ul.dg-reading-list" in browse_sort_content
    assert "data-dg-sort-direction" in browse_sort_content
    assert "defaultSortDirection" in browse_sort_content
    assert 'data-dg-highlight-view="default"' in browse_sort_content
    assert "renderDoneViews" in browse_sort_content
    assert "highlightPreferenceKey = 'docflow.highlight-sort'" in browse_sort_content
    assert "window.localStorage.getItem(highlightPreferenceKey) === 'on'" in browse_sort_content
    assert "window.localStorage.setItem(highlightPreferenceKey, highlightsFirst ? 'on' : 'off')" in browse_sort_content
    assert "syncToggleState(toggle, highlightsFirst)" in browse_sort_content
    assert "dataset.dgHighlightLast" in browse_sort_content
    assert "bLast - aLast" in browse_sort_content
    assert "data-dg-content-filter" in browse_sort_content
    assert "data-dg-content-filter-pool" in browse_sort_content
    assert "activeFilterKey" in browse_sort_content
    assert "renderSuggestedFilters" in browse_sort_content
    assert "normalizeText" in browse_sort_content
    assert "contentTermsForNode" in browse_sort_content
    assert "matchesFilterTerms" in browse_sort_content
    assert "isMultiWordFilter" in browse_sort_content
    assert "suggestedFilterSample" in browse_sort_content
    assert "JSON.parse(node.dataset.dgFilterTerms || '[]')" in browse_sort_content
    assert "data-dg-filter-summary" in browse_sort_content
    assert "contentFilterPreferencePrefix = 'docflow.content-filter.'" in browse_sort_content
    assert "contentFilterSamplePrefix = 'docflow.content-filter-sample.'" in browse_sort_content
    assert "listScrollPositionPrefix = 'docflow.list-scroll.'" in browse_sort_content
    assert "window.history.scrollRestoration = 'manual'" in browse_sort_content
    assert "function saveListScrollPosition()" in browse_sort_content
    assert "function restoreListScrollPosition()" in browse_sort_content
    assert "function installListScrollPersistence()" in browse_sort_content
    assert "window.addEventListener('pagehide', saveListScrollPosition)" in browse_sort_content
    assert "scheduleListScrollRestore()" in browse_sort_content
    assert "contentFilterPreferencePrefix + variant" in browse_sort_content
    assert "contentFilterSamplePrefix + filterDirectoryPath()" in browse_sort_content
    assert "listScrollPositionPrefix + window.location.pathname" in browse_sort_content
    assert "window.sessionStorage.getItem(key)" in browse_sort_content
    assert "window.sessionStorage.setItem(key, JSON.stringify({ terms }))" in browse_sort_content
    assert "window.sessionStorage.getItem(contentFilterSampleKey())" in browse_sort_content
    assert "window.sessionStorage.setItem(contentFilterSampleKey(), JSON.stringify(sample))" in browse_sort_content
    assert "window.sessionStorage.setItem(" in browse_sort_content
    assert "const reuseStoredSample = true" in browse_sort_content
    assert "renderSuggestedFilters(filterSlot, savedFilterTerms, reuseStoredSample)" in browse_sort_content
    assert "data-dg-content-filter-random" in browse_sort_content
    assert "renderSuggestedFilters(filterSlot, '', false)" in browse_sort_content
    assert "saveContentFilterPreference(activeFilterKey ? (button.getAttribute('data-dg-filter-terms') || '') : '')" in browse_sort_content
    assert "dgWorking" not in browse_sort_content

    root_content = posts_root_page.read_text(encoding="utf-8")
    assert "Posts 2026/</a> <span class='dg-count'>(1)</span>" in root_content
    assert "Posts 2026/</a><span class='dg-date'>" not in root_content

    images_root_content = images_root_page.read_text(encoding="utf-8")
    assert "Images 2026/</a> <span class='dg-count'>(1)</span>" in images_root_content
    assert "Images 2026/</a><span class='dg-date'>" not in images_root_content

    content = posts_year_page.read_text(encoding="utf-8")
    assert "Sample Title" not in content
    assert " · Sample Title" not in content
    assert "🔥" not in content
    assert "🟡" in content
    assert "doc.md" not in content
    assert "data-dg-sort-toggle" in content
    assert "Highlight: off" in content
    assert "<div class='dg-legend'>🟡 highlight</div>" not in content
    assert "data-dg-content-filter-pool=" not in content
    assert "data-dg-content-filter-random" not in content
    assert "data-dg-content-filter=" not in content
    assert 'data-dg-summary="AI math note about Python and Spain."' in content
    assert "data-dg-filter-summary" not in content
    assert "data-dg-sortable='1'" in content
    assert "data-dg-working" not in content
    assert "data-dg-done" not in content
    assert "data-dg-highlighted='1'" in content
    assert f"data-dg-highlight-last='{highlight_store.latest_highlight_epoch(saved_highlights):.6f}'" in content
    assert "<script src='/assets/browse-sort.js?v=20261130-all-topics' defer></script>" in content
    assert 'data-api-action="to-reading"' not in content
    assert '/posts/raw/Posts%202026/doc.html' in content

    pdf_content = pdfs_year_page.read_text(encoding="utf-8")
    assert "/pdfs/view/Pdfs%202026/paper.pdf" in pdf_content
    assert 'data-api-action="to-reading"' not in pdf_content
    assert 'data-api-action="to-done"' not in pdf_content

    browse_home_content = browse_home.read_text(encoding="utf-8")
    assert "Incoming" not in browse_home_content
    assert "🟡 highlight" not in browse_home_content
    assert "data-dg-sort-toggle" not in browse_home_content
    assert "data-dg-content-filter-pool" not in browse_home_content
    assert "data-dg-content-filter-random" not in browse_home_content
    assert "data-dg-search-input" not in browse_home_content
    assert "data-dg-search-button" not in browse_home_content
    assert "dg-browse-search-data" not in browse_home_content
    assert "🔵 working" not in browse_home_content
    assert "🟢 done" not in browse_home_content
    assert 'href="podcasts/">Podcasts/</a> <span class=\'dg-count\'>(1)</span>' in browse_home_content
    assert 'href="posts/">Posts/</a> <span class=\'dg-count\'>(1)</span>' in browse_home_content
    assert 'href="tweets/">Tweets/</a> <span class=\'dg-count\'>(0)</span>' in browse_home_content
    assert 'href="pdfs/">Pdfs/</a> <span class=\'dg-count\'>(1)</span>' in browse_home_content
    assert 'href="images/">Images/</a> <span class=\'dg-count\'>(1)</span>' in browse_home_content
    assert 'href="posts/">Posts (1)/</a>' not in browse_home_content
    assert browse_home_content.find('href="posts/">Posts/') < browse_home_content.find('href="tweets/">Tweets/')
    assert browse_home_content.find('href="tweets/">Tweets/') < browse_home_content.find('href="podcasts/">Podcasts/')
    assert browse_home_content.find('href="podcasts/">Podcasts/') < browse_home_content.find('href="pdfs/">Pdfs/')
    assert browse_home_content.find('href="pdfs/">Pdfs/') < browse_home_content.find('href="images/">Images/')

    site_home_content = site_home.read_text(encoding="utf-8")
    assert "data-dg-search-input" in site_home_content
    assert "data-dg-search-button" in site_home_content
    assert "data-dg-search-random" in site_home_content
    assert "data-dg-search-tweets" in site_home_content
    assert "data-dg-search-summaries" in site_home_content
    assert "data-dg-history-link>History</a>" in site_home_content
    assert "dg-browse-search-data" not in site_home_content
    assert "dg-search-suggestions" not in site_home_content
    assert '"stem": "doc"' not in site_home_content
    assert "fetch('/search-index.json')" in site_home_content
    assert "fetch('/history-index.json',{cache:'no-store'})" in site_home_content
    assert "entries.filter" in site_home_content
    assert "Search title text or term + term" in site_home_content
    assert "function queryTerms(v)" in site_home_content
    assert "split(/\\s+\\+\\s+/)" in site_home_content
    assert "const includeTweets=!tweetsToggle||tweetsToggle.checked;" in site_home_content
    assert "function wholeTermMatch(title,term)" in site_home_content
    assert "'iu').test(title)" in site_home_content
    assert "title.indexOf(term)" not in site_home_content
    assert "dg-search-results" in site_home_content
    assert "docflow.home.search" in site_home_content
    assert "docflow.home.search.tweets" in site_home_content
    assert "docflow.home.search.summaries" in site_home_content
    assert "Math.random()" in site_home_content
    assert "saveSearch(norm(input.value));render(null);input.focus();" in site_home_content
    assert "input.value=suggestions[Math.floor(Math.random()*suggestions.length)];run();" not in site_home_content
    assert "window.addEventListener('pageshow',function(){if(input.value){run();}})" in site_home_content
    assert site_home_content.find("data-dg-history-link") < site_home_content.find("Rebuild browse + reading + done")
    assert site_home_content.find("Rebuild browse + reading + done") < site_home_content.find("data-dg-search-input")

    search_index_payload = json.loads(search_index.read_text(encoding="utf-8"))
    assert search_index_payload["version"] == 1
    search_entries = {entry["name"]: entry for entry in search_index_payload["entries"]}
    assert search_entries["doc.html"]["stem"] == "doc"
    assert search_entries["doc.html"]["folder"] == "Posts 2026"
    assert search_entries["doc.html"]["category"] == "posts"
    assert isinstance(search_index_payload["suggestions"], list)

    history_index_payload = json.loads(history_index.read_text(encoding="utf-8"))
    assert history_index_payload["version"] == 1
    assert [entry["path"] for entry in history_index_payload["entries"]] == [
        "Pdfs/Pdfs 2026/paper.pdf",
        "Posts/Posts 2026/doc.html",
    ]
    assert history_index_payload["entries"][0]["page"] == 3
    assert history_index_payload["entries"][1]["progress"] == 0.24


def test_browse_search_entries_include_full_name_folder_and_viewer_url(tmp_path: Path):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 2026"
    pdfs = base / "Pdfs" / "Pdfs 2025"
    posts.mkdir(parents=True)
    pdfs.mkdir(parents=True)
    (posts / "Alan Kay on objects.html").write_text("<html><body>Article</body></html>", encoding="utf-8")
    (pdfs / "Notes from Alan Kay.pdf").write_bytes(b"%PDF-1.4\n")

    entries = build_browse_index._collect_browse_search_entries(base, build_browse_index._category_roots(base))

    alan_entries = {entry["name"]: entry for entry in entries}
    assert alan_entries["Alan Kay on objects.html"]["stem"] == "Alan Kay on objects"
    assert alan_entries["Alan Kay on objects.html"]["folder"] == "Posts 2026"
    assert alan_entries["Alan Kay on objects.html"]["category"] == "posts"
    assert alan_entries["Alan Kay on objects.html"]["href"] == "/posts/raw/Posts%202026/Alan%20Kay%20on%20objects.html"
    assert alan_entries["Notes from Alan Kay.pdf"]["folder"] == "Pdfs 2025"
    assert alan_entries["Notes from Alan Kay.pdf"]["category"] == "pdfs"
    assert alan_entries["Notes from Alan Kay.pdf"]["href"] == "/pdfs/view/Pdfs%202025/Notes%20from%20Alan%20Kay.pdf"


def test_browse_search_entries_sort_by_markdown_docflow_ingested_at(tmp_path: Path):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 2026"
    posts.mkdir(parents=True)
    older_html = posts / "Older mtime but newer ingest.html"
    older_html.write_text("<html><body>Newer ingest</body></html>", encoding="utf-8")
    older_html.with_suffix(".md").write_text(
        "---\ndocflow_ingested_at: 2026-05-20T10:00:00Z\n---\n\n# Newer ingest\n",
        encoding="utf-8",
    )
    newer_html = posts / "Newer mtime but older ingest.html"
    newer_html.write_text("<html><body>Older ingest</body></html>", encoding="utf-8")
    newer_html.with_suffix(".md").write_text(
        "---\ndocflow_ingested_at: 2026-05-19T10:00:00Z\n---\n\n# Older ingest\n",
        encoding="utf-8",
    )
    os.utime(older_html, (1_700_000_000, 1_700_000_000))
    os.utime(newer_html, (1_800_000_000, 1_800_000_000))

    entries = build_browse_index._collect_browse_search_entries(base, build_browse_index._category_roots(base))

    names = [entry["name"] for entry in entries]
    assert names.index("Older mtime but newer ingest.html") < names.index("Newer mtime but older ingest.html")


def test_browse_search_entries_include_tweet_titles_with_consolidated_anchor(tmp_path: Path):
    base = tmp_path / "base"
    tweets = base / "Tweets" / "Tweets 2026"
    tweets.mkdir(parents=True)
    (tweets / "Tweet - Example Author - File Title With Apple Inside.md").write_text(
        "\n".join(
            [
                "---",
                "source: tweet",
                "title: Tweet by Example Author (@example)",
                "tweet_consolidated_url: /tweets/raw/Tweets%202026/Tweets%202026-05-19.html#tweet-example",
                "tweet_consolidated_anchor: tweet-example",
                "---",
                "",
                "# Tweet by Example Author (@example)",
                "",
                "Tweet body.",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (tweets / "Tweet - Example Author - File Title With Apple Inside.html").write_text("<html><body>Tweet</body></html>", encoding="utf-8")

    entries = build_browse_index._collect_browse_search_entries(base, build_browse_index._category_roots(base))

    title_entries = [entry for entry in entries if entry["stem"] == "Tweet - Example Author - File Title With Apple Inside"]
    assert title_entries == [
        {
            "stem": "Tweet - Example Author - File Title With Apple Inside",
            "name": "Tweet - Example Author - File Title With Apple Inside",
            "href": "/tweets/raw/Tweets%202026/Tweets%202026-05-19.html#tweet-example",
            "folder": "Tweets 2026 / Tweet",
            "category": "tweets",
        }
    ]
    assert all(entry["href"] != "/tweets/raw/Tweets%202026/Tweet%20-%20Example%20Author%20-%20File%20Title%20With%20Apple%20Inside.html" for entry in entries)


def test_browse_search_entries_skip_tweet_markdown_without_consolidated_anchor(tmp_path: Path):
    base = tmp_path / "base"
    tweets = base / "Tweets" / "Tweets 2026"
    tweets.mkdir(parents=True)
    (tweets / "loose-tweet.md").write_text(
        "---\nsource: tweet\ntitle: Loose tweet title\n---\n\n# Loose tweet title\n",
        encoding="utf-8",
    )

    entries = build_browse_index._collect_browse_search_entries(base, build_browse_index._category_roots(base))

    assert all(entry["stem"] != "Loose tweet title" for entry in entries)


def test_browse_search_suggestions_are_derived_from_indexed_titles():
    entries = [
        {"stem": "Alan Kay on objects", "name": "Alan Kay on objects.html", "href": "#", "folder": "Posts 2026", "category": "posts"},
        {"stem": "Notes from Alan Kay", "name": "Notes from Alan Kay.pdf", "href": "#", "folder": "Pdfs 2025", "category": "pdfs"},
        {"stem": "Artificial intelligence and creativity", "name": "Artificial intelligence and creativity.html", "href": "#", "folder": "Posts 2026", "category": "posts"},
        {"stem": "Podcast title should not suggest", "name": "Podcast title should not suggest.html", "href": "#", "folder": "Podcasts 2026", "category": "podcasts"},
        {"stem": "Tweet title should not suggest", "name": "Tweet title should not suggest", "href": "#", "folder": "Tweets 2026 / Tweet", "category": "tweets"},
    ]

    suggestions = build_browse_index._collect_browse_search_suggestions(entries, limit=20)

    assert "Alan Kay" in suggestions
    assert "Artificial intelligence" in suggestions
    assert "Notes from Alan" not in suggestions
    assert "Podcast title" not in suggestions
    assert "Tweet title" not in suggestions
    assert len(suggestions) <= 20
    assert build_browse_index.SEARCH_SUGGESTION_LIMIT == 400
    assert build_browse_index.CONTENT_FILTER_POOL_LIMIT == 400


def test_content_filter_vocab_is_loaded_from_json(tmp_path: Path):
    vocab_path = tmp_path / "content_filter_vocab.json"
    vocab_path.write_text(
        json.dumps(
            {
                "search_suggestion_stopwords": ["Según"],
                "content_filter_stopwords": ["Must"],
                "search_suggestion_generic_words": ["Guide"],
                "content_filter_generic_words": ["Topic"],
                "content_filter_generic_single_words": ["Real"],
            }
        ),
        encoding="utf-8",
    )

    vocab = build_browse_index._load_content_filter_vocab(vocab_path)

    assert vocab["search_suggestion_stopwords"] == {"segun"}
    assert vocab["content_filter_stopwords"] == {"must"}
    assert vocab["search_suggestion_generic_words"] == {"guide"}
    assert vocab["content_filter_generic_words"] == {"topic"}
    assert vocab["content_filter_generic_single_words"] == {"real"}


def test_build_browse_site_loads_content_filter_vocab_from_state(tmp_path: Path):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 2026"
    posts.mkdir(parents=True)
    (posts / "doc.html").write_text("<html><body>Doc</body></html>", encoding="utf-8")
    vocab_path = build_browse_index.content_filter_vocab_path(base)
    vocab_path.parent.mkdir(parents=True)
    vocab_path.write_text(
        json.dumps({"content_filter_stopwords": ["customsemanticjunk"]}),
        encoding="utf-8",
    )

    build_browse_index.build_browse_site(base)

    assert vocab_path == base / "state" / "content_filter_vocab.json"
    assert not build_browse_index._is_content_filter_term("customsemanticjunk")


def test_content_filter_pool_uses_titles_and_summaries_without_common_phrases():
    entries = [
        build_browse_index.BrowseEntry(
            name="alan.html",
            href="#",
            mtime=0,
            is_dir=False,
            icon="",
            filter_text=(
                "Alan Kay on objects. "
                "The summary links Alan Kay to object oriented programming and personal computing."
            ),
        ),
        build_browse_index.BrowseEntry(
            name="ai.html",
            href="#",
            mtime=0,
            is_dir=False,
            icon="",
            filter_text=(
                "Artificial intelligence and creativity. "
                "The summary studies creative AI systems and artistic tools."
            ),
        ),
        build_browse_index.BrowseEntry(
            name="housing.html",
            href="#",
            mtime=0,
            is_dir=False,
            icon="",
            filter_text=(
                "Housing crisis in Spain. "
                "The summary covers rental markets in Madrid and Barcelona."
            ),
        ),
    ]

    pool = build_browse_index._content_filter_pool(entries, limit=20)

    assert "object oriented" in pool
    assert "artificial intelligence" in pool
    assert "rental markets" in pool
    assert "The summary" not in pool
    assert not any("summary" in phrase.lower() for phrase in pool)


def test_content_filter_pool_includes_specific_unigrams_and_bigrams():
    entries = []
    for index in range(20):
        theme = "robotics" if index < 5 else "privacy law" if index < 10 else f"local archive topic {index}"
        entries.append(
            build_browse_index.BrowseEntry(
                name=f"doc-{index}.html",
                href="#",
                mtime=0,
                is_dir=False,
                icon="",
                filter_text=f"{theme}. Topic context.",
            )
        )

    pool = [term.lower() for term in build_browse_index._content_filter_pool(entries, limit=40)]

    assert "robotics" in pool
    assert "privacy law" in pool


def test_content_filter_pool_filters_common_theme_words_without_losing_specific_bigrams():
    entries = []
    for index in range(12):
        parts = [f"local marker {index}"]
        if index < 3:
            parts.extend(["must upgrade", "other details", "does happen", "real marker", "real estate"])
            parts.append("urban planning")
        entries.append(
            build_browse_index.BrowseEntry(
                name=f"doc-{index}.html",
                href="#",
                mtime=0,
                is_dir=False,
                icon="",
                filter_text=". ".join(parts) + ".",
            )
        )

    pool = [term.lower() for term in build_browse_index._content_filter_pool(entries, limit=20)]

    assert "must" not in pool
    assert "other" not in pool
    assert "does" not in pool
    assert "real" not in pool
    assert "real estate" in pool
    assert "urban planning" in pool


def test_content_filter_pool_does_not_emit_internal_boundary_terms():
    entries = []
    for index in range(10):
        text = "Models. Agents. Protocol design." if index < 3 else f"local marker {index}"
        entries.append(
            build_browse_index.BrowseEntry(
                name=f"doc-{index}.html",
                href="#",
                mtime=0,
                is_dir=False,
                icon="",
                filter_text=text,
            )
        )

    pool = [term.lower() for term in build_browse_index._content_filter_pool(entries, limit=20)]

    assert pool
    assert "models dgfilterboundary" not in pool
    assert not any("dgfilterboundary" in term for term in pool)
    assert not build_browse_index._is_content_filter_term("models dgfilterboundary")


def test_content_filter_pool_discards_terms_without_real_matches():
    pool = build_browse_index._content_filter_pool_terms_with_matches(
        ["Models and agents. Protocol design."],
        ["models", "models dgfilterboundary", "missing topic", "protocol design"],
    )

    assert pool == ["models", "protocol design"]


def test_build_browse_site_reuses_content_filter_cache(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    podcasts = base / "Podcasts" / "Podcasts 2026"
    podcasts.mkdir(parents=True)
    for index in range(5):
        html = podcasts / f"doc-{index}.html"
        html.write_text(f"<html><body>Doc {index}</body></html>", encoding="utf-8")
        summary = "semantic retrieval cluster" if index < 2 else f"distinct marker {index}"
        html.with_suffix(".md").write_text(
            f"---\ndocflow_summary: {summary}\n---\n\n# Doc {index}\n",
            encoding="utf-8",
        )

    build_browse_index.build_browse_site(base)
    assert build_browse_index.content_filter_cache_path(base).exists()

    def fail_pool(_entries, _limit=build_browse_index.CONTENT_FILTER_POOL_LIMIT):
        raise AssertionError("content filter pool should come from cache")

    monkeypatch.setattr(build_browse_index, "_content_filter_pool", fail_pool)

    build_browse_index.build_browse_site(base)


def test_build_browse_site_invalidates_content_filter_cache_when_text_changes(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    podcasts = base / "Podcasts" / "Podcasts 2026"
    podcasts.mkdir(parents=True)
    docs = []
    for index in range(5):
        html = podcasts / f"doc-{index}.html"
        docs.append(html)
        html.write_text(f"<html><body>Doc {index}</body></html>", encoding="utf-8")
        html.with_suffix(".md").write_text(
            f"---\ndocflow_summary: initial topic {index}\n---\n\n# Doc {index}\n",
            encoding="utf-8",
        )

    build_browse_index.build_browse_site(base)
    docs[0].with_suffix(".md").write_text(
        "---\ndocflow_summary: changed semantic retrieval\n---\n\n# Changed\n",
        encoding="utf-8",
    )

    original_pool = build_browse_index._content_filter_pool
    calls = []

    def spy_pool(entries, limit=build_browse_index.CONTENT_FILTER_POOL_LIMIT):
        calls.append([entry.name for entry in entries])
        return original_pool(entries, limit)

    monkeypatch.setattr(build_browse_index, "_content_filter_pool", spy_pool)

    build_browse_index.build_browse_site(base)

    assert calls


def test_rebuild_browse_for_path_reuses_content_filter_cache(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    podcasts = base / "Podcasts" / "Podcasts 2026"
    podcasts.mkdir(parents=True)
    for index in range(5):
        html = podcasts / f"doc-{index}.html"
        html.write_text(f"<html><body>Doc {index}</body></html>", encoding="utf-8")
        summary = "semantic retrieval cluster" if index < 2 else f"distinct marker {index}"
        html.with_suffix(".md").write_text(
            f"---\ndocflow_summary: {summary}\n---\n\n# Doc {index}\n",
            encoding="utf-8",
        )

    build_browse_index.build_browse_site(base)

    def fail_pool(_entries, _limit=build_browse_index.CONTENT_FILTER_POOL_LIMIT):
        raise AssertionError("partial rebuild should reuse cached filter data")

    monkeypatch.setattr(build_browse_index, "_content_filter_pool", fail_pool)

    result = build_browse_index.rebuild_browse_for_path(base, "Podcasts/Podcasts 2026/doc-0.html")

    assert result["mode"] == "partial"
    assert "/browse/podcasts/Podcasts 2026/" in result["updated"]


def test_rebuild_browse_for_path_reuses_cached_filter_source_text(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    podcasts = base / "Podcasts" / "Podcasts 2026"
    podcasts.mkdir(parents=True)
    html = podcasts / "doc.html"
    html.write_text("<html><body>Doc</body></html>", encoding="utf-8")
    html.with_suffix(".md").write_text(
        "---\ndocflow_summary: cached semantic summary\n---\n\n# Doc\n",
        encoding="utf-8",
    )
    build_browse_index.build_browse_site(base)

    def fail_filter_text(_path):
        raise AssertionError("unchanged Markdown metadata should come from cache")

    monkeypatch.setattr(build_browse_index, "_filter_text_for_path", fail_filter_text)

    result = build_browse_index.rebuild_browse_for_path(base, "Podcasts/Podcasts 2026/doc.html")

    assert result["mode"] == "partial"


def test_rebuild_browse_for_deleted_path_reuses_content_filter_cache(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    podcasts = base / "Podcasts" / "Podcasts 2026"
    podcasts.mkdir(parents=True)
    docs = []
    for index in range(5):
        html = podcasts / f"doc-{index}.html"
        docs.append(html)
        html.write_text(f"<html><body>Doc {index}</body></html>", encoding="utf-8")
        html.with_suffix(".md").write_text(
            f"---\ndocflow_summary: semantic cluster {index}\n---\n\n# Doc {index}\n",
            encoding="utf-8",
        )

    build_browse_index.build_browse_site(base)
    docs[0].unlink()
    docs[0].with_suffix(".md").unlink()

    def fail_pool(_entries, _limit=build_browse_index.CONTENT_FILTER_POOL_LIMIT):
        raise AssertionError("deleting an entry should reuse cached filter data")

    monkeypatch.setattr(build_browse_index, "_content_filter_pool", fail_pool)

    result = build_browse_index.rebuild_browse_for_path(base, "Podcasts/Podcasts 2026/doc-0.html")

    assert result["mode"] == "partial"
    year_page = base / "_site" / "browse" / "podcasts" / "Podcasts 2026" / "index.html"
    assert "doc-0.html" not in year_page.read_text(encoding="utf-8")


def test_rebuild_browse_for_deleted_path_reuses_legacy_content_filter_cache(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    podcasts = base / "Podcasts" / "Podcasts 2026"
    podcasts.mkdir(parents=True)
    docs = []
    for index in range(3):
        html = podcasts / f"doc-{index}.html"
        docs.append(html)
        html.write_text(f"<html><body>Doc {index}</body></html>", encoding="utf-8")

    build_browse_index.build_browse_site(base)
    cache_path = build_browse_index.content_filter_cache_path(base)
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    for page in cache["pages"].values():
        page.pop("filter_texts", None)
    cache_path.write_text(json.dumps(cache), encoding="utf-8")
    docs[0].unlink()

    def fail_pool(_entries, _limit=build_browse_index.CONTENT_FILTER_POOL_LIMIT):
        raise AssertionError("legacy cache should support a deletion without recomputing")

    monkeypatch.setattr(build_browse_index, "_content_filter_pool", fail_pool)

    build_browse_index.rebuild_browse_for_path(base, "Podcasts/Podcasts 2026/doc-0.html")


def test_content_filter_pool_falls_back_to_titles_when_summaries_are_missing():
    entries = [
        build_browse_index.BrowseEntry(
            name="adaptive-learning.html",
            href="#",
            mtime=0,
            is_dir=False,
            icon="",
            filter_text="Adaptive learning systems",
        ),
    ]

    assert "adaptive learning" in build_browse_index._content_filter_pool(entries, limit=10)


def test_filter_text_for_path_uses_full_summary_without_truncating(tmp_path: Path):
    html_path = tmp_path / "doc.html"
    html_path.write_text("<html></html>", encoding="utf-8")
    late_marker = "late semantic marker"
    long_summary = " ".join(["introductory context"] * 80) + f" {late_marker}"
    html_path.with_suffix(".md").write_text(
        "---\n"
        "title: Full summary article\n"
        f"docflow_summary: {long_summary}\n"
        "---\n\n"
        "# Full summary article\n",
        encoding="utf-8",
    )

    filter_text = build_browse_index._filter_text_for_path(html_path)

    assert late_marker in filter_text


def test_content_filter_terms_for_text_intersects_pool_with_document_text():
    terms = build_browse_index._content_filter_terms_for_text(
        "Machine-learning systems improve retrieval. Privacy appears only as context.",
        ["machine learning", "privacy law", "retrieval"],
    )

    assert terms == ("machine learning", "retrieval")


def test_content_filter_pool_discards_too_common_phrases_and_keeps_specific_recurring_terms():
    entries = []
    for index in range(40):
        specific = "rare thematic cluster" if index < 3 else f"unique local topic {index}"
        entries.append(
            build_browse_index.BrowseEntry(
                name=f"doc-{index}.html",
                href="#",
                mtime=0,
                is_dir=False,
                icon="",
                filter_text=f"Common signal phrase. {specific}.",
            )
        )

    pool = build_browse_index._content_filter_pool(entries, limit=20)

    assert "rare thematic" in pool
    assert "common signal" not in pool
    assert not any(phrase.startswith("unique local") for phrase in pool)


def test_content_filter_pool_prefers_intermediate_coverage():
    entries = []
    for index in range(50):
        parts = ["common shared phrase"]
        if index < 12:
            parts.append("climate adaptation")
        if 20 <= index < 22:
            parts.append("tiny rare cluster")
        parts.append(f"local document marker {index}")
        entries.append(
            build_browse_index.BrowseEntry(
                name=f"doc-{index}.html",
                href="#",
                mtime=0,
                is_dir=False,
                icon="",
                filter_text=". ".join(parts) + ".",
            )
        )

    pool = build_browse_index._content_filter_pool(entries, limit=20)

    assert "climate adaptation" in pool
    assert "common shared phrase" not in pool
    assert "tiny rare cluster" not in pool


def test_content_filter_pool_fallback_uses_statistical_coverage(monkeypatch):
    monkeypatch.setattr(build_browse_index, "_content_filter_pool_sklearn", lambda texts, limit: None)
    entries = []
    for index in range(40):
        parts = ["generic article signal"]
        if index < 8:
            parts.append("semantic retrieval")
        if index == 20:
            parts.append("single oddity")
        entries.append(
            build_browse_index.BrowseEntry(
                name=f"doc-{index}.html",
                href="#",
                mtime=0,
                is_dir=False,
                icon="",
                filter_text=". ".join(parts) + ".",
            )
        )

    pool = build_browse_index._content_filter_pool(entries, limit=20)

    assert "semantic retrieval" in pool
    assert "generic article signal" not in pool
    assert "single oddity" not in pool


def test_browse_hides_reading_items_without_touching_mtime(tmp_path: Path):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 2026"
    posts.mkdir(parents=True)

    first = posts / "a.html"
    second = posts / "b.html"
    first.write_text("<html><title>A</title><body>A</body></html>", encoding="utf-8")
    second.write_text("<html><title>B</title><body>B</body></html>", encoding="utf-8")
    os.utime(first, (1_700_000_100, 1_700_000_100))
    os.utime(second, (1_700_000_000, 1_700_000_000))

    mtime_b_before = second.stat().st_mtime
    site_state.set_reading_path(base, "Posts/Posts 2026/b.html")

    build_browse_index.build_browse_site(base)
    year_page = base / "_site" / "browse" / "posts" / "Posts 2026" / "index.html"
    html = year_page.read_text(encoding="utf-8")

    assert "b.html" not in html
    assert "a.html" in html
    assert abs(second.stat().st_mtime - mtime_b_before) < 0.001
    assert "<span class='dg-date'> — " not in html


def test_browse_hides_recently_staged_items(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 2026"
    posts.mkdir(parents=True)

    reading_doc = posts / "reading.html"
    done_doc = posts / "done.html"
    rest_doc = posts / "rest.html"
    reading_doc.write_text("<html><body>Reading</body></html>", encoding="utf-8")
    done_doc.write_text("<html><body>Done</body></html>", encoding="utf-8")
    rest_doc.write_text("<html><body>Rest</body></html>", encoding="utf-8")

    os.utime(reading_doc, (1_700_000_050, 1_700_000_050))
    os.utime(done_doc, (1_700_000_100, 1_700_000_100))
    # Keep a very recent mtime so rest beats done once done has no stage priority.
    os.utime(rest_doc, (1_900_000_200, 1_900_000_200))

    times = iter(["2026-02-01T10:00:00Z", "2026-02-01T10:00:05Z"])
    monkeypatch.setattr(site_state, "_utc_now_iso", lambda: next(times))
    site_state.set_reading_path(base, "Posts/Posts 2026/reading.html")
    site_state.set_done_path(base, "Posts/Posts 2026/done.html")

    build_browse_index.build_browse_site(base)
    year_page = base / "_site" / "browse" / "posts" / "Posts 2026" / "index.html"
    html = year_page.read_text(encoding="utf-8")

    assert "reading.html" not in html
    assert "done.html" not in html
    assert "rest.html" in html


def test_browse_hides_reading_and_done(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 2026"
    posts.mkdir(parents=True)

    reading = posts / "reading.html"
    done_old = posts / "done-old.html"
    done_new = posts / "done-new.html"
    other = posts / "other.html"
    reading.write_text("<html><body>Reading</body></html>", encoding="utf-8")
    done_old.write_text("<html><body>Done old</body></html>", encoding="utf-8")
    done_new.write_text("<html><body>Done new</body></html>", encoding="utf-8")
    other.write_text("<html><body>Other</body></html>", encoding="utf-8")

    os.utime(reading, (1_700_000_000, 1_700_000_000))
    os.utime(done_old, (1_700_000_400, 1_700_000_400))
    os.utime(done_new, (1_700_000_100, 1_700_000_100))
    os.utime(other, (1_700_000_900, 1_700_000_900))

    done_times = iter(["2026-02-01T10:00:00Z", "2026-02-01T10:00:05Z", "2026-02-01T10:00:10Z"])
    monkeypatch.setattr(site_state, "_utc_now_iso", lambda: next(done_times))

    site_state.set_reading_path(base, "Posts/Posts 2026/reading.html")
    site_state.set_done_path(base, "Posts/Posts 2026/done-old.html")
    site_state.set_done_path(base, "Posts/Posts 2026/done-new.html")

    build_browse_index.build_browse_site(base)
    year_page = base / "_site" / "browse" / "posts" / "Posts 2026" / "index.html"
    html = year_page.read_text(encoding="utf-8")

    assert "reading.html" not in html
    assert "done-new.html" not in html
    assert "done-old.html" not in html
    assert "other.html" in html


def test_tweets_listing_hides_secondary_title_text(tmp_path: Path):
    base = tmp_path / "base"
    tweets = base / "Tweets" / "Tweets 2026"
    tweets.mkdir(parents=True)

    tweet = tweets / "Tweets 2026-01-02.html"
    tweet.write_text("<html><title>Tweet Title Extra</title><body>Tweets</body></html>", encoding="utf-8")

    build_browse_index.build_browse_site(base)
    year_page = base / "_site" / "browse" / "tweets" / "Tweets 2026" / "index.html"
    content = year_page.read_text(encoding="utf-8")

    assert "Tweet Title Extra" not in content
    assert " · Tweet Title Extra" not in content


def test_pdfs_root_is_sorted_by_year_desc(tmp_path: Path):
    base = tmp_path / "base"
    pdfs_2024 = base / "Pdfs" / "Pdfs 2024"
    pdfs_2026 = base / "Pdfs" / "Pdfs 2026"
    pdfs_2024.mkdir(parents=True)
    pdfs_2026.mkdir(parents=True)
    (pdfs_2024 / "older.pdf").write_bytes(b"%PDF-1.4\n")
    (pdfs_2026 / "newer.pdf").write_bytes(b"%PDF-1.4\n")

    build_browse_index.build_browse_site(base)

    root_page = base / "_site" / "browse" / "pdfs" / "index.html"
    content = root_page.read_text(encoding="utf-8")
    assert content.find("Pdfs 2026/") < content.find("Pdfs 2024/")
    assert "Pdfs 2026/</a> <span class='dg-count'>(1)</span>" in content
    assert "Pdfs 2026/</a><span class='dg-date'>" not in content


def test_posts_root_is_sorted_by_year_desc(tmp_path: Path):
    base = tmp_path / "base"
    posts_1990 = base / "Posts" / "Posts 1990"
    posts_2026 = base / "Posts" / "Posts 2026"
    posts_1990.mkdir(parents=True)
    posts_2026.mkdir(parents=True)
    (posts_1990 / "old.html").write_text("<html><body>1990</body></html>", encoding="utf-8")
    (posts_2026 / "new.html").write_text("<html><body>2026</body></html>", encoding="utf-8")

    build_browse_index.build_browse_site(base)

    root_page = base / "_site" / "browse" / "posts" / "index.html"
    content = root_page.read_text(encoding="utf-8")
    assert content.find("Posts 2026/") < content.find("Posts 1990/")


def test_tweets_root_is_sorted_by_year_desc(tmp_path: Path):
    base = tmp_path / "base"
    tweets_2025 = base / "Tweets" / "Tweets 2025"
    tweets_2026 = base / "Tweets" / "Tweets 2026"
    tweets_2025.mkdir(parents=True)
    tweets_2026.mkdir(parents=True)
    (tweets_2025 / "Tweets 2025-12-31.html").write_text("<html><body>2025</body></html>", encoding="utf-8")
    (tweets_2026 / "Tweets 2026-01-01.html").write_text("<html><body>2026</body></html>", encoding="utf-8")

    build_browse_index.build_browse_site(base)

    root_page = base / "_site" / "browse" / "tweets" / "index.html"
    content = root_page.read_text(encoding="utf-8")
    assert content.find("Tweets 2026/") < content.find("Tweets 2025/")
    assert "Tweets 2026/</a> <span class='dg-count'>(1)</span>" in content
    assert "Tweets 2026/</a><span class='dg-date'>" not in content


def test_current_year_browse_pages_group_articles_by_relative_time(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    monkeypatch.setattr(build_browse_index, "_local_today", lambda: date(2026, 5, 18))

    categories = [
        ("posts", "Posts", "Posts 2026", "post"),
        ("tweets", "Tweets", "Tweets 2026", "tweet"),
        ("podcasts", "Podcasts", "Podcasts 2026", "podcast"),
    ]
    dated_files = [
        ("today", datetime(2026, 5, 18, 12, tzinfo=timezone.utc)),
        ("yesterday", datetime(2026, 5, 17, 12, tzinfo=timezone.utc)),
        ("last-seven", datetime(2026, 5, 14, 12, tzinfo=timezone.utc)),
        ("last-thirty", datetime(2026, 4, 25, 12, tzinfo=timezone.utc)),
        ("april", datetime(2026, 4, 10, 12, tzinfo=timezone.utc)),
        ("march", datetime(2026, 3, 20, 12, tzinfo=timezone.utc)),
        ("february", datetime(2026, 2, 5, 12, tzinfo=timezone.utc)),
    ]

    for _, root_name, year_dir_name, prefix in categories:
        year_dir = base / root_name / year_dir_name
        year_dir.mkdir(parents=True)
        for suffix, mtime in dated_files:
            doc = year_dir / f"{prefix}-{suffix}.html"
            doc.write_text(f"<html><body>{prefix} {suffix}</body></html>", encoding="utf-8")
            if root_name == "Posts":
                doc.with_suffix(".md").write_text(
                    f"---\ndocflow_ingested_at: {mtime.isoformat().replace('+00:00', 'Z')}\n---\n\n# {prefix} {suffix}\n",
                    encoding="utf-8",
                )
            epoch = mtime.timestamp()
            os.utime(doc, (epoch, epoch))

    build_browse_index.build_browse_site(base)

    for category, _, year_dir_name, prefix in categories:
        page = base / "_site" / "browse" / category / year_dir_name / "index.html"
        content = page.read_text(encoding="utf-8")

        assert "<h3 class='dg-time-heading'>Hoy</h3>" in content
        assert "<h3 class='dg-time-heading'>Ayer</h3>" in content
        assert "<h3 class='dg-time-heading'>Últimos 7 días</h3>" in content
        assert "<h3 class='dg-time-heading'>Últimos 30 días</h3>" in content
        assert "<h3 class='dg-time-heading'>Abril 2026</h3>" in content
        assert "<h3 class='dg-time-heading'>Marzo 2026</h3>" in content
        assert "<h3 class='dg-time-heading'>Febrero 2026</h3>" in content
        assert content.find("Hoy") < content.find(f">{prefix}-today.html</a>")
        assert content.find("Ayer") < content.find(f">{prefix}-yesterday.html</a>")
        assert content.find("Últimos 7 días") < content.find(f">{prefix}-last-seven.html</a>")
        assert content.find("Últimos 30 días") < content.find(f">{prefix}-last-thirty.html</a>")
        assert content.find("Abril 2026") < content.find(f">{prefix}-april.html</a>")
        assert content.find("Marzo 2026") < content.find(f">{prefix}-march.html</a>")
        assert content.find("Febrero 2026") < content.find(f">{prefix}-february.html</a>")


def test_non_current_year_browse_pages_group_by_month(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    monkeypatch.setattr(build_browse_index, "_local_today", lambda: date(2026, 5, 18))
    posts = base / "Posts" / "Posts 2025"
    posts.mkdir(parents=True)
    old = posts / "old.html"
    old.write_text("<html><body>Old</body></html>", encoding="utf-8")
    old.with_suffix(".md").write_text(
        "---\ndocflow_original_published_at: 2025-12-20\n---\n\n# Old\n",
        encoding="utf-8",
    )
    old_epoch = datetime(2026, 1, 20, 12, tzinfo=timezone.utc).timestamp()
    os.utime(old, (old_epoch, old_epoch))

    build_browse_index.build_browse_site(base)

    page = base / "_site" / "browse" / "posts" / "Posts 2025" / "index.html"
    content = page.read_text(encoding="utf-8")
    assert "<h3 class='dg-time-heading'>Diciembre 2025</h3>" in content
    assert "<h3 class='dg-time-heading'>Enero 2026</h3>" not in content
    assert "old.html" in content


def test_previous_year_browse_pages_group_by_month(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    monkeypatch.setattr(build_browse_index, "_local_today", lambda: date(2026, 5, 18))
    posts = base / "Posts" / "Posts 2025"
    posts.mkdir(parents=True)

    april = posts / "april.html"
    march = posts / "march.html"
    april.write_text("<html><body>April</body></html>", encoding="utf-8")
    march.write_text("<html><body>March</body></html>", encoding="utf-8")
    april.with_suffix(".md").write_text(
        "---\ndocflow_ingested_at: 2025-04-10T12:00:00Z\n---\n\n# April\n",
        encoding="utf-8",
    )
    march.with_suffix(".md").write_text(
        "---\ndocflow_ingested_at: 2025-03-10T12:00:00Z\n---\n\n# March\n",
        encoding="utf-8",
    )
    wrong_epoch = datetime(2026, 1, 10, 12, tzinfo=timezone.utc).timestamp()
    os.utime(april, (wrong_epoch, wrong_epoch))
    os.utime(march, (wrong_epoch, wrong_epoch))

    build_browse_index.build_browse_site(base)

    page = base / "_site" / "browse" / "posts" / "Posts 2025" / "index.html"
    content = page.read_text(encoding="utf-8")
    assert "<h3 class='dg-time-heading'>Abril 2025</h3>" in content
    assert "<h3 class='dg-time-heading'>Marzo 2025</h3>" in content
    assert content.find("Abril 2025") < content.find(">april.html</a>")
    assert content.find("Marzo 2025") < content.find(">march.html</a>")
    assert content.find("Abril 2025") < content.find("Marzo 2025")


def test_posts_browse_months_prefer_ingested_over_original_date(tmp_path: Path, monkeypatch):
    base = tmp_path / "base"
    monkeypatch.setattr(build_browse_index, "_local_today", lambda: date(2026, 5, 18))
    posts = base / "Posts" / "Posts 2025"
    posts.mkdir(parents=True)

    article = posts / "article.html"
    article.write_text("<html><body>Article</body></html>", encoding="utf-8")
    article.with_suffix(".md").write_text(
        "---\n"
        "docflow_ingested_at: 2025-12-20T12:00:00Z\n"
        "docflow_original_published_at: 2025-01-05\n"
        "---\n\n# Article\n",
        encoding="utf-8",
    )
    wrong_epoch = datetime(2026, 2, 10, 12, tzinfo=timezone.utc).timestamp()
    os.utime(article, (wrong_epoch, wrong_epoch))

    build_browse_index.build_browse_site(base)

    page = base / "_site" / "browse" / "posts" / "Posts 2025" / "index.html"
    content = page.read_text(encoding="utf-8")
    assert "<h3 class='dg-time-heading'>Diciembre 2025</h3>" in content
    assert "<h3 class='dg-time-heading'>Enero 2025</h3>" not in content
    assert "<h3 class='dg-time-heading'>Febrero 2026</h3>" not in content


def test_posts_1990_browse_page_groups_docflow_dates_by_year(tmp_path: Path):
    base = tmp_path / "base"
    posts = base / "Posts" / "Posts 1990"
    posts.mkdir(parents=True)
    unknown = posts / "unknown.html"
    unknown.write_text("<html><body>Unknown</body></html>", encoding="utf-8")
    unknown.with_suffix(".md").write_text("---\n---\n\n# Unknown\n", encoding="utf-8")
    original = posts / "original.html"
    original.write_text("<html><body>Original</body></html>", encoding="utf-8")
    original.with_suffix(".md").write_text(
        "---\ndocflow_original_published_at: 1998-07-10\n---\n\n# Original\n",
        encoding="utf-8",
    )
    ingested = posts / "ingested.html"
    ingested.write_text("<html><body>Ingested</body></html>", encoding="utf-8")
    ingested.with_suffix(".md").write_text(
        "---\ndocflow_ingested_at: 2000-02-20T12:00:00Z\n---\n\n# Ingested\n",
        encoding="utf-8",
    )
    epoch = datetime(2026, 1, 10, 12, tzinfo=timezone.utc).timestamp()
    for path in (unknown, original, ingested):
        os.utime(path, (epoch, epoch))

    build_browse_index.build_browse_site(base)

    page = base / "_site" / "browse" / "posts" / "Posts 1990" / "index.html"
    content = page.read_text(encoding="utf-8")
    assert "<h3 class='dg-time-heading'>2000</h3>" in content
    assert "<h3 class='dg-time-heading'>1998</h3>" in content
    assert "<h3 class='dg-time-heading'>Sin fecha</h3>" in content
    assert content.find("2000") < content.find(">ingested.html</a>")
    assert content.find("1998") < content.find(">original.html</a>")
    assert content.find("Sin fecha") < content.find(">unknown.html</a>")
    assert "Febrero 2000" not in content
    assert "unknown.html" in content


def test_full_browse_rebuild_removes_obsolete_category_pages(tmp_path: Path):
    base = tmp_path / "base"
    posts_1999 = base / "Posts" / "Posts 1999"
    posts_1999.mkdir(parents=True)
    (posts_1999 / "old.html").write_text("<html><body>Old</body></html>", encoding="utf-8")

    build_browse_index.build_browse_site(base)
    stale_page = base / "_site" / "browse" / "posts" / "Posts 1999" / "index.html"
    assert stale_page.exists()

    shutil.rmtree(posts_1999)
    build_browse_index.build_browse_site(base)

    assert not stale_page.exists()


def test_rebuild_browse_for_path_updates_only_target_branch(tmp_path: Path):
    base = tmp_path / "base"
    posts_2025 = base / "Posts" / "Posts 2025"
    posts_2026 = base / "Posts" / "Posts 2026"
    posts_2025.mkdir(parents=True)
    posts_2026.mkdir(parents=True)

    old_doc = posts_2025 / "old.html"
    new_doc = posts_2026 / "new.html"
    old_doc.write_text("<html><body>Old</body></html>", encoding="utf-8")
    new_doc.write_text("<html><body>New</body></html>", encoding="utf-8")

    build_browse_index.build_browse_site(base)
    untouched_page = base / "_site" / "browse" / "posts" / "Posts 2025" / "index.html"
    target_page = base / "_site" / "browse" / "posts" / "Posts 2026" / "index.html"
    category_root_page = base / "_site" / "browse" / "posts" / "index.html"
    untouched_mtime_before = untouched_page.stat().st_mtime
    category_root_mtime_before = category_root_page.stat().st_mtime

    site_state.set_done_path(base, "Posts/Posts 2026/new.html")
    time.sleep(1.1)
    result = build_browse_index.rebuild_browse_for_path(base, "Posts/Posts 2026/new.html")

    assert result["mode"] == "partial"
    assert result["category"] == "posts"
    assert "/browse/posts/Posts 2026/" in result["updated"]
    target_content = target_page.read_text(encoding="utf-8")
    assert "new.html" not in target_content
    assert "🟢" not in target_content
    assert abs(untouched_page.stat().st_mtime - untouched_mtime_before) < 0.001
    assert abs(category_root_page.stat().st_mtime - category_root_mtime_before) < 0.001


def test_posts_use_only_saved_browse_topics(tmp_path, monkeypatch):
    from bs4 import BeautifulSoup

    for year, names in ((2026, ("assigned", "unassigned", "pending", "moved")), (2025, ("old",))):
        folder = tmp_path / "Posts" / f"Posts {year}"
        folder.mkdir(parents=True)
        for name in names:
            (folder / f"{name}.html").write_text("<html></html>")

    state = tmp_path / "state"
    state.mkdir()
    (state / "reading.json").write_text(json.dumps({"items": {"Posts/Posts 2026/moved.html": {}}}))
    (state / "post_topics_2026.json").write_text(json.dumps({
        "version": 1,
        "items": {
            "Posts/Posts 2026/assigned.html": {
                "topics": {"0.5": ["programar_con_ia", "irrelevant"], "0.7": []}
            },
            "Posts/Posts 2026/unassigned.html": {
                "topics": {"0.5": [], "0.7": ["riesgos_de_ia"]}
            },
            "Posts/Posts 2026/moved.html": {
                "topics": {"0.5": ["mundo_apple"]}
            },
        },
    }))

    def no_automatic_topics(*args, **kwargs):
        pytest.fail("Posts must skip automatic topical filters")

    monkeypatch.setattr(build_browse_index, "_content_filter_pool", no_automatic_topics)
    monkeypatch.setattr(build_browse_index, "_cached_filter_data_for_path", no_automatic_topics)
    build_browse_index.build_browse_site(tmp_path)
    root = tmp_path / "_site" / "browse" / "posts"

    page = BeautifulSoup((root / "Posts 2026/index.html").read_text(), "html.parser")
    assert [b.get_text() for b in page.select("button[data-dg-content-filter]")] == ["Programar con IA", "Otros"]
    assert len(page.select("[data-dg-random-post]")) == 1
    assert not page.select("[data-dg-content-filter-pool], [data-dg-content-filter-random]")
    assert [li.a.get_text() for li in page.select("li[data-dg-filter-terms='[\"programar_con_ia\"]']")] == [
        "assigned.html"
    ]
    assert [li.a.get_text() for li in page.select("li[data-dg-filter-terms='[\"_other\"]']")] == [
        "unassigned.html"
    ]
    assert page.find("a", string="pending.html").find_parent("li")["data-dg-filter-terms"] == "[]"
    assert not page.find("a", string="moved.html")

    old_page = BeautifulSoup((root / "Posts 2025/index.html").read_text(), "html.parser")
    assert old_page.select_one("[data-dg-sort-toggle]")
    assert old_page.select_one("[data-dg-random-post]")
    assert not old_page.select_one("[data-dg-shuffle-post-topics]")
    assert not old_page.select("[data-dg-content-filter], [data-dg-content-filter-random]")

    (state / "post_topics_2026.json").unlink()
    build_browse_index.rebuild_browse_for_path(tmp_path, "Posts/Posts 2026/assigned.html")
    assert "data-dg-content-filter=" not in (root / "Posts 2026/index.html").read_text()


def test_post_topic_controls_limit_visible_buttons_with_two_dice():
    from bs4 import BeautifulSoup

    labels = {f"theme_{i}": f"Theme {i}" for i in range(8)}
    entry = build_browse_index.BrowseEntry(
        "example.html", "/example.html", 0, False, "",
        filter_terms=(*labels, build_browse_index.OTHER_POST_TOPIC),
    )
    markup = build_browse_index._post_topic_controls([entry], labels, random_post=True)
    page = BeautifulSoup(markup, "html.parser")

    visible = page.select("button[data-dg-content-filter]:not([hidden])")
    assert len(visible) == 6
    assert visible[-1].get_text() == "Otros"
    assert page.select_one("[data-dg-sort-toggle] + [data-dg-all-post-topics]").get_text() == "Todos los temas"
    assert page.select_one("[data-dg-all-post-topics]")["aria-pressed"] == "false"
    assert len(page.select("button[data-dg-post-topic][hidden]")) == 3
    assert page.select_one("button[data-dg-shuffle-post-topics]")["data-dg-shuffle-post-topics"] == "5"
    assert page.select_one("button[data-dg-random-post]").get_text() == "🎲 Artículo"
