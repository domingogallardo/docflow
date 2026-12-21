from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from web_clipper_wrapper import (
    _html_bridge_redirect_url,
    attempts_for_url,
    author_metadata,
    build_template,
    clean_html_for_markdown,
    default_output_path,
    download_url_to_markdown,
    fetch_html,
    markdown_quality,
    original_published_metadata,
    read_urls_from_file,
    resolve_node_bin,
    strip_frontmatter,
)
from utils import markdown_to_html, split_front_matter


def test_medium_download_uses_exact_rss_article_with_title_and_images(tmp_path, monkeypatch):
    from web_clipper_wrapper import DEFAULT_CLIPPER_CLI

    if not DEFAULT_CLIPPER_CLI.exists() or not shutil.which("node"):
        pytest.skip("Local Obsidian Clipper CLI required")
    url = "https://writer.medium.com/requested-0123456789ab?source=rss"
    rss = """<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"
                  xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
      <item><title>Another story</title><link>https://writer.medium.com/another-0123456789ac</link>
        <content:encoded><![CDATA[<p>Wrong article text</p>]]></content:encoded></item>
      <item><title>Science &amp; art</title><link>https://writer.medium.com/new-slug-0123456789ab</link>
        <dc:creator>Example Author</dc:creator><pubDate>Wed, 18 Nov 2026 10:22:51 GMT</pubDate>
        <content:encoded><![CDATA[
          <p>A public story about art and science, complete with an illustration.</p>
          <figure><img src="https://cdn-images-1.medium.com/illustration.jpg">
            <figcaption>Original image credit</figcaption></figure>
          <img src="https://medium.com/_/stat?referrerSource=full_rss" width="1" height="1">
        ]]></content:encoded></item>
    </channel></rss>"""

    def get(feed, **kwargs):
        assert feed == "https://writer.medium.com/feed"
        return SimpleNamespace(content=rss.encode(), raise_for_status=lambda: None)

    monkeypatch.setattr("web_clipper_wrapper.requests.get", get)
    source_tweet = "https://x.com/user/status/102"
    result = download_url_to_markdown(
        url, output_dir=tmp_path, min_chars=20, min_words=5,
        source_x_post_url=source_tweet, tweet_weekly_week="2026-W48",
    )
    markdown = result.output_path.read_text()
    meta, body = split_front_matter(markdown)
    html = markdown_to_html(markdown)
    assert result.attempt_name == "medium-rss"
    assert meta["title"] == "Science & art"
    assert meta["author"] == "Example Author"
    assert meta["source_url"] == meta["docflow_post_url"] == url
    assert meta["tweet_url"] == source_tweet
    assert meta["tweet_weekly_week"] == "2026-W48"
    assert meta["docflow_ingested_at"]
    assert meta["docflow_original_published_at"] == "2026-11-18T10:22:51Z"
    assert meta["docflow_original_published_source"] == "rss:pubDate"
    assert "# Science &amp; art" in body
    assert 'src="https://cdn-images-1.medium.com/illustration.jpg"' in html
    assert "Original image credit" in html
    assert "Wrong article text" not in body
    assert "/_/stat" not in body


@pytest.mark.parametrize("feed_content", [
    b"not RSS",
    b"<rss><channel><item><link>https://medium.com/@writer/other-0123456789ac</link></item></channel></rss>",
    b"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
        <link>https://medium.com/@writer/requested-0123456789ab</link><title>Requested</title>
        <description>Preview only</description></item></channel></rss>""",
    b"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
        <link>https://medium.com/@writer/requested-0123456789ab</link><title>Requested</title>
        <content:encoded><![CDATA[<p>Too short.</p>]]></content:encoded></item></channel></rss>""",
])
def test_medium_download_falls_back_to_page_without_usable_rss(tmp_path, monkeypatch, feed_content):
    url = "https://medium.com/@writer/requested-0123456789ab"

    def get(feed, **kwargs):
        assert feed == "https://medium.com/feed/@writer"
        return SimpleNamespace(content=feed_content, raise_for_status=lambda: None)

    def fetch_page(requested):
        assert requested == url
        return "<article><p>The requested full website article has enough text.</p></article>", url

    def clip(**kwargs):
        page = kwargs["html_path"].read_text()
        markdown = "Too short." if "Too short." in page else "The requested full website article has enough text."
        kwargs["output_path"].write_text(markdown)

    monkeypatch.setattr("web_clipper_wrapper.requests.get", get)
    monkeypatch.setattr("web_clipper_wrapper.fetch_html", fetch_page)
    monkeypatch.setattr("web_clipper_wrapper.run_clipper", clip)
    result = download_url_to_markdown(url, output_dir=tmp_path, min_chars=20, min_words=5)
    assert result.attempt_name == "content"
    assert "The requested full website article" in result.output_path.read_text()


def test_read_urls_from_file_extracts_and_dedupes(tmp_path: Path):
    links = tmp_path / "links.txt"
    links.write_text(
        "\n".join(
            [
                "# ignored",
                "",
                "https://example.com/one",
                "- later: https://example.com/two).",
                "https://example.com/one",
                "not a url",
            ]
        ),
        encoding="utf-8",
    )

    assert read_urls_from_file(links) == [
        "https://example.com/one",
        "https://example.com/two",
    ]


def test_inline_placeholder_preserves_nested_article(monkeypatch):
    from bs4 import BeautifulSoup

    soup = BeautifulSoup('<img src="data:image/png;base64,abc"><article>Body<img src="photo.jpg"></article>', "html.parser")
    soup.img.append(soup.article.extract())
    monkeypatch.setattr("web_clipper_wrapper.BeautifulSoup", lambda *args: soup)
    cleaned, removed = clean_html_for_markdown("")
    assert removed == 1
    assert "Body" in cleaned and "photo.jpg" in cleaned


def test_clean_html_removes_data_images_but_keeps_remote_images():
    html = """
    <article>
      <p>Hello</p>
      <img src="data:image/png;base64,AAAA" alt="inline">
      <img src="https://example.com/image.png" alt="remote">
    </article>
    """

    cleaned, removed = clean_html_for_markdown(html)

    assert removed == 1
    assert "data:image" not in cleaned
    assert "https://example.com/image.png" in cleaned


def test_clean_html_resolves_relative_images_against_document_base():
    html = """
    <html>
      <head><base href="/"></head>
      <body>
        <img src="images/article/photo.avif" alt="relative">
        <img src="https://cdn.example/photo.jpg" alt="absolute">
      </body>
    </html>
    """

    cleaned, removed = clean_html_for_markdown(
        html,
        base_url="https://example.com/posts/article/",
    )

    assert removed == 0
    assert 'src="https://example.com/images/article/photo.avif"' in cleaned
    assert 'src="https://cdn.example/photo.jpg"' in cleaned


def test_clean_html_resolves_document_relative_links_and_media():
    html = """
    <html>
      <head><base href="/"></head>
      <body>
        <a href="/pdf/main.pdf">Preprint</a>
        <a href="supplement.html">Supplement</a>
        <a href="#methods">Methods</a>
        <a href="mailto:team@example.com">Contact</a>
        <video poster="img/poster.webp"><source src="media/demo.webm"></video>
      </body>
    </html>
    """

    cleaned, removed = clean_html_for_markdown(
        html,
        base_url="https://example.com/posts/article/",
    )

    assert removed == 0
    assert 'href="https://example.com/pdf/main.pdf"' in cleaned
    assert 'href="https://example.com/supplement.html"' in cleaned
    assert 'href="#methods"' in cleaned
    assert 'href="mailto:team@example.com"' in cleaned
    assert 'poster="https://example.com/img/poster.webp"' in cleaned
    assert 'src="https://example.com/media/demo.webm"' in cleaned


def test_clean_html_keeps_data_images_when_removal_is_disabled():
    html = '<img src="data:image/png;base64,AAAA" alt="inline">'

    cleaned, removed = clean_html_for_markdown(
        html,
        base_url="https://example.com/article/",
        remove_data_images=False,
    )

    assert removed == 0
    assert "data:image/png;base64,AAAA" in cleaned


def test_clean_html_restores_app_store_artwork():
    from bs4 import BeautifulSoup

    html = """
    <figure><picture>
      <source srcset="https://is1-ssl.mzstatic.com/large.webp 1200w,/small.webp 320w">
      <source srcset="https://is1-ssl.mzstatic.com/large.jpg 1200w">
      <img src="/assets/artwork/1x1.gif" alt="Scene">
    </picture><figcaption>Scene caption</figcaption></figure>
    <picture><source srcset="invalid"><img src="/assets/artwork/1x1.gif"></picture>
    <picture><source srcset="/other.jpg 500w"><img src="/real.jpg"></picture>
    """
    cleaned, _ = clean_html_for_markdown(html, base_url="https://apps.apple.com/es/story/id123")
    soup = BeautifulSoup(cleaned, "html.parser")
    assert [img["src"] for img in soup.find_all("img")] == [
        "https://is1-ssl.mzstatic.com/large.webp",
        "https://apps.apple.com/assets/artwork/1x1.gif",
        "https://apps.apple.com/real.jpg",
    ]
    assert soup.find("img")["alt"] == "Scene"
    assert soup.find("figcaption").get_text() == "Scene caption"


def test_clean_html_removes_script_and_template_payloads_but_keeps_article_content():
    html = """
    <article><p>Visible article text.</p></article>
    <script>self.__next_f.push('large serialized application state')</script>
    <template><p>Transport payload</p></template>
    """

    cleaned, removed = clean_html_for_markdown(html)

    assert removed == 0
    assert "Visible article text." in cleaned
    assert "serialized application state" not in cleaned
    assert "Transport payload" not in cleaned


def test_clean_html_removes_responsive_noscript_duplicates():
    from bs4 import BeautifulSoup

    html = """
    <article><figure>
      <img src="https://i.blogs.es/hash/photo/450_1000.jpeg"
           srcset="https://i.blogs.es/hash/photo/1366_2000.jpeg 1366w">
      <noscript><img src="https://i.blogs.es/hash/photo/450_1000.jpeg"></noscript>
      <figcaption>Photo caption</figcaption>
    </figure><figure>
      <img src="large.jpg" srcset="small.jpg 450w, large.jpg 1366w">
      <noscript><img src="small.jpg"></noscript>
    </figure></article>
    """

    cleaned, removed = clean_html_for_markdown(html)
    soup = BeautifulSoup(cleaned, "html.parser")

    assert removed == 0  # This counter tracks data images only.
    assert len(soup.find_all("img")) == 2
    assert not soup.find("noscript")
    assert "1366_2000.jpeg 1366w" in cleaned
    assert "Photo caption" in cleaned


def test_clean_html_preserves_fallback_only_images_and_distinct_fallbacks():
    from bs4 import BeautifulSoup

    html = """
    <article>
      <figure><noscript><img src="only.jpg"></noscript></figure>
      <figure><img src="main.jpg"><noscript><img src="other.jpg"></noscript></figure>
      <figure><img src="repeated.jpg"></figure>
      <figure><noscript><img src="repeated.jpg"></noscript></figure>
    </article>
    """

    cleaned, _ = clean_html_for_markdown(html)
    soup = BeautifulSoup(cleaned, "html.parser")

    assert [img["src"] for img in soup.find_all("img")] == [
        "only.jpg", "main.jpg", "other.jpg", "repeated.jpg", "repeated.jpg",
    ]


def test_clean_html_keeps_noscript_text_when_removing_duplicate_image():
    html = '<figure><img src="photo.jpg"><noscript><img src="photo.jpg">Credit</noscript></figure>'

    cleaned, _ = clean_html_for_markdown(html)

    assert cleaned.count("<img") == 1
    assert "Credit" in cleaned


def test_clean_html_removes_reader_threads_and_preserves_editorial_comments():
    html = """
    <article>
      <h1>Article title</h1>
      <div class="entry-content">
        <p>Opening paragraph.</p>
        <section id="comments">
          <h2>Comentarios</h2>
          <p>Editorial remarks.</p>
          <figure><img src="photo.jpg"><figcaption>Photo credit</figcaption></figure>
        </section>
        <p>Closing paragraph.</p>
      </div>
      <div class="comments-area">
        <h2 class="comments-title">372 Comentarios</h2>
        <ol class="comment-list">
          <li><article><p>Reader comment.</p></article>
            <ol><li><p>Reader reply.</p></li></ol>
          </li>
        </ol>
        <div class="comment-respond">Leave a reply</div>
      </div>
    </article>
    <div id="disqus_thread">Embedded discussion.</div>
    """

    cleaned, removed = clean_html_for_markdown(html)

    assert removed == 0
    assert '<section id="comments">' in cleaned
    assert "<h2>Comentarios</h2>" in cleaned
    assert "Editorial remarks." in cleaned
    assert 'src="photo.jpg"' in cleaned
    assert "<figcaption>Photo credit</figcaption>" in cleaned
    assert "Closing paragraph." in cleaned
    assert "372 Comentarios" not in cleaned
    assert "Reader comment." not in cleaned
    assert "Reader reply." not in cleaned
    assert "Leave a reply" not in cleaned
    assert "Embedded discussion." not in cleaned


def test_clean_html_removes_classic_wordpress_thread_with_its_heading():
    html = """
    <article><p>Article text.</p></article>
    <section id="comments">
      <h2>Discussion</h2>
      <ul class="commentlist"><li>Reader comment.</li></ul>
    </section>
    """

    cleaned, _ = clean_html_for_markdown(html)

    assert cleaned.strip() == "<article><p>Article text.</p></article>"


def test_clean_html_removes_publisher_controls_before_svg_conversion():
    html = """
    <main>
      <div class="nav__local"><p>Duplicate title</p>
        <div class="comments-button"><svg><title>Comment</title></svg></div>
        <button>Read Later</button>
      </div>
      <h1>Microscopic images</h1>
      <div class="social-links"><a href="/share">
        <svg viewBox="0 0 50 50"><title>Facebook</title><path d="M13 16"/></svg>
      </a></div>
      <div class="comments-button"><a href="#comments">Comments</a></div>
      <div role="toolbar"><svg><title>Copy link</title></svg></div>
      <nav>Navigation</nav><form><button>Subscribe</button></form>
      <p>Living cells under the microscope.</p>
      <figure><img src="/cells.webp"><figcaption>Neurons</figcaption></figure>
      <video><source src="/cells.mp4"></video>
    </main>
    """
    cleaned, removed = clean_html_for_markdown(html, base_url="https://example.com/")

    assert removed == 0
    for label in ("Duplicate title", "Comment", "Facebook", "Copy link", "Read Later",
                  "Navigation", "Subscribe"):
        assert label not in cleaned
    assert "Microscopic images" in cleaned
    assert "Living cells under the microscope." in cleaned
    assert "Neurons" in cleaned
    assert 'src="https://example.com/cells.webp"' in cleaned
    assert 'src="https://example.com/cells.mp4"' in cleaned


def test_clean_html_preserves_editorial_svg_and_article_links():
    html = """
    <article><a href="/research">Research</a>
      <figure><svg role="img" viewBox="0 0 600 400">
        <title>Cell structure</title><path d="M10 20"/>
      </svg><figcaption>Cell diagram</figcaption></figure>
      <svg aria-hidden="true"><path d="M0 0"/></svg>
      <svg role="presentation"><path d="M1 1"/></svg>
      <img src="/diagram.svg">
    </article>
    """
    cleaned, _ = clean_html_for_markdown(html)

    assert cleaned.count("<svg") == 1
    assert "Cell structure" in cleaned
    assert "Cell diagram" in cleaned
    assert 'href="/research"' in cleaned
    assert 'src="/diagram.svg"' in cleaned


@pytest.mark.parametrize("decorative_attribute", ['aria-hidden="true"', 'role="presentation"'])
def test_clean_html_removes_nested_decorative_svg_and_preserves_editorial_svg(
    decorative_attribute,
):
    html = (
        f'<svg {decorative_attribute}><svg><title>Menu icon</title></svg></svg>'
        '<svg role="img"><title>Cell structure</title></svg>'
    )

    cleaned, _ = clean_html_for_markdown(html)

    assert cleaned == '<svg role="img"><title>Cell structure</title></svg>'


def test_html_bridge_redirect_url_reads_substack_title_bridge():
    html = (
        '<head><noscript><meta http-equiv="refresh" '
        'content="0;URL=https://example.substack.com/p/post?x=1&amp;triedRedirect=true">'
        "</noscript>"
        "<title>https://example.substack.com/p/post?x=1&amp;triedRedirect=true</title>"
        "</head>"
    )

    assert _html_bridge_redirect_url(html) == (
        "https://example.substack.com/p/post?x=1&triedRedirect=true"
    )


def test_fetch_html_uses_detected_encoding_when_header_has_no_charset(monkeypatch):
    class FakeResponse:
        content = "<p>\u00a0\u2744</p>".encode("utf-8")
        headers = {"content-type": "text/html"}
        apparent_encoding = "utf-8"
        url = "https://example.com/article"

        def raise_for_status(self):
            pass

    def fake_get(url, headers, timeout):
        return FakeResponse()

    monkeypatch.setattr("web_clipper_wrapper.requests.get", fake_get)

    html, final_url = fetch_html("https://example.com/article")

    assert html == "<p>\u00a0\u2744</p>"
    assert "Â" not in html
    assert final_url == "https://example.com/article"


def test_markdown_quality_rejects_frontmatter_only():
    quality = markdown_quality(
        '---\nsource: "https://example.com"\n---\n',
        min_chars=20,
        min_words=2,
    )

    assert not quality.usable
    assert quality.reason == "body too short"


def test_markdown_quality_accepts_article_body():
    body = " ".join(["word"] * 130)
    quality = markdown_quality(
        f'---\nsource: "https://example.com"\n---\n{body}',
        min_chars=20,
        min_words=120,
    )

    assert quality.usable
    assert quality.reason == "ok"


@pytest.mark.parametrize(("body", "reason"), [
    ("word " * 39 + "words", "ok"),
    ("word " * 39 + "word", "body too short"),
    ("article " * 38 + "article", "too few words"),
])
def test_markdown_quality_default_minimums(body, reason):
    quality = markdown_quality(f"---\ntitle: Ignored for length\n---\n{body}")

    assert quality.usable == (reason == "ok")
    assert quality.reason == reason


def test_markdown_quality_rejects_data_images():
    body = " ".join(["word"] * 130)
    quality = markdown_quality(
        f"{body}\n![](data:image/png;base64,AAAA)",
        min_chars=20,
        min_words=120,
    )

    assert not quality.usable
    assert quality.reason == "contains data:image payloads"


def test_clean_html_drops_inline_video_posters_but_preserves_video_sources():
    html = '''<article><img src="photo.jpg">
    <video poster="data:image/gif;base64,AAAA" controls>
      <source src="movie.mp4" type="video/mp4">
    </video><video poster="cover.jpg" src="other.mp4"></video></article>'''
    cleaned, removed = clean_html_for_markdown(html, base_url="https://example.com/post/")
    assert removed == 1
    assert "data:image" not in cleaned
    assert '<video controls="">' in cleaned
    assert 'src="https://example.com/post/movie.mp4"' in cleaned
    assert 'poster="https://example.com/post/cover.jpg"' in cleaned
    assert 'src="https://example.com/post/photo.jpg"' in cleaned


def test_clean_html_keeps_inline_video_poster_when_requested():
    cleaned, removed = clean_html_for_markdown(
        '<video poster="data:image/gif;base64,AAAA" src="movie.mp4"></video>',
        remove_data_images=False,
    )
    assert removed == 0
    assert 'poster="data:image/gif;base64,AAAA"' in cleaned


def test_markdown_quality_accepts_image_data_examples_in_code():
    body = "Article text. " * 100
    for example in (
        '\n```json\n{"url": "data:image/png;base64,..."}\n```',
        '\nUse `data:image/png;base64,...` for an image.',
        '\n<pre><code>data:image/png;base64,...</code></pre>',
        '\n    data:image/png;base64,...\n',
    ):
        quality = markdown_quality(body + "\n" + example)
        assert quality.usable, example
        assert quality.data_image_count == 0


def test_markdown_quality_still_rejects_real_inline_media_alongside_code():
    body = "Article text. " * 100
    example = '\n```json\n{"url": "data:image/png;base64,..."}\n```\n'
    for media in (
        '![](data:image/png;base64,AAAA)',
        '<img src="data:image/png;base64,AAAA">',
        '<video poster="data:image/gif;base64,AAAA" src="movie.mp4"></video>',
    ):
        quality = markdown_quality(body + example + media)
        assert not quality.usable
        assert quality.data_image_count == 1


def test_markdown_quality_rejects_escaped_json_payload():
    escaped_comments = "<\\\\/p>\\\\n".join(["Comment"] * 25)
    noisy_body = (
        '\\["\\n\\n# Title\\n\\nBody text",'
        '"childrenIDs":[1,2],'
        '"content":"' + escaped_comments + '"}'
    )
    quality = markdown_quality(noisy_body, min_chars=20, min_words=2)

    assert not quality.usable
    assert quality.reason == "looks like escaped JSON instead of Markdown"


def test_markdown_quality_rejects_json_wrapped_escaped_markdown_destinations():
    noisy_body = (
        '\\["Intro [first](\\"https://example.com/one\\") and '
        '[second](\\"/two\\")", "more text"\\]'
    )

    quality = markdown_quality(noisy_body, min_chars=20, min_words=2)

    assert not quality.usable
    assert quality.reason == (
        "contains escaped Markdown destinations in a JSON-like wrapper"
    )


def test_strip_frontmatter_returns_body_only():
    assert strip_frontmatter("---\na: b\n---\nBody\n") == "Body"


def test_original_published_metadata_prefers_html_structured_date():
    html = """
    <html><head>
      <script type="application/ld+json">
        {"@type": "Article", "datePublished": "2026-05-02"}
      </script>
    </head></html>
    """
    markdown = "Published May 1, 2026\n\nBody"

    metadata = original_published_metadata(
        html,
        markdown,
        url="https://example.com/2026/05/03/article",
    )

    assert metadata == {
        "docflow_original_published_at": "2026-05-02",
        "docflow_original_published_source": "json_ld:datePublished",
    }


def test_original_published_metadata_uses_markdown_before_url_path():
    metadata = original_published_metadata(
        "<html></html>",
        "Published May 2, 2026\n\nBody",
        url="https://example.com/2026/05/03/article",
    )

    assert metadata == {
        "docflow_original_published_at": "2026-05-02",
        "docflow_original_published_source": "markdown_text:first_lines",
    }


def test_author_metadata_reads_json_ld_article_author():
    html = """
    <html><head>
      <script type="application/ld+json">
        {
          "@type": "BlogPosting",
          "author": {"@type": "Person", "name": "M.G. Siegler"}
        }
      </script>
    </head></html>
    """

    assert author_metadata(html) == {"author": "M.G. Siegler"}


def test_author_metadata_reads_json_ld_graph_article_author():
    html = """
    <html><head>
      <script type="application/ld+json">
        {
          "@context": "https://schema.org",
          "@graph": [
            {"@type": "WebSite", "name": "Example"},
            {
              "@type": ["Article", "BlogPosting"],
              "author": [
                {"@type": "Person", "name": "Ada Lovelace"},
                {"@type": "Person", "name": "Grace Hopper"}
              ]
            }
          ]
        }
      </script>
    </head></html>
    """

    assert author_metadata(html) == {"author": "Ada Lovelace, Grace Hopper"}


def test_author_metadata_uses_meta_author_fallback():
    html = '<html><head><meta name="author" content="Tyler Cowen"></head></html>'

    assert author_metadata(html) == {"author": "Tyler Cowen"}


def test_author_metadata_ignores_url_only_article_author():
    html = (
        '<html><head><meta property="article:author" '
        'content="https://example.com/authors/alice"></head></html>'
    )

    assert author_metadata(html) == {}


def test_build_template_requests_author_from_clipper():
    attempt = attempts_for_url("https://example.com/article")[0]

    template = build_template(attempt)

    assert {"name": "author", "value": "{{author}}", "type": "multitext"} in template["properties"]


def test_attempts_for_esade_include_domain_rule_after_content():
    attempts = [attempt.name for attempt in attempts_for_url("https://www.esade.edu/post")]

    assert attempts[:2] == ["content", "esade-content-text"]
    assert "article" in attempts


def test_attempts_for_substack_include_body_markup_after_content():
    attempts = [attempt.name for attempt in attempts_for_url("https://nanothoughts.substack.com/p/x")]

    assert attempts[:2] == ["content", "substack-body-markup"]


def test_attempts_for_lesswrong_include_post_content_after_content():
    attempts = [
        attempt.name
        for attempt in attempts_for_url(
            "https://www.lesswrong.com/posts/abc/example"
        )
    ]

    assert attempts[:2] == ["content", "lesswrong-post-content"]


def test_attempts_for_marginal_revolution_include_entry_content_after_content():
    attempts = attempts_for_url(
        "https://marginalrevolution.com/marginalrevolution/2026/05/example.html"
    )

    assert [attempt.name for attempt in attempts[:2]] == [
        "content",
        "marginalrevolution-entry-content",
    ]
    assert "{{selectorHtml:.byline|markdown}}" in attempts[1].content_format


def test_attempts_for_thenewthings_include_beehiiv_content_after_content():
    attempts = [
        attempt.name
        for attempt in attempts_for_url(
            "https://thenewthings.com/p/example"
        )
    ]

    assert attempts[:2] == ["content", "beehiiv-content-blocks"]


def test_attempts_include_body_as_last_generic_fallback():
    attempts = attempts_for_url("https://michaelnotebook.com/projects.html")
    names = [attempt.name for attempt in attempts]

    assert names[-1] == "body"
    assert attempts[-1].content_format == "{{selectorHtml:body|markdown}}"


def test_default_output_path_uses_url_slug(tmp_path: Path):
    path = default_output_path(
        tmp_path,
        "https://www.esade.edu/ecpol/es/blog/radiografia-del-alquiler/",
    )

    assert path == tmp_path / "clipper-radiografia-del-alquiler.md"


def test_resolve_node_bin_accepts_explicit_path(tmp_path: Path):
    node = tmp_path / "node"
    node.write_text("#!/bin/sh\n", encoding="utf-8")

    assert resolve_node_bin(str(node)) == str(node)


def test_resolve_node_bin_raises_for_missing_custom_binary():
    try:
        resolve_node_bin("definitely-missing-node-for-docflow-tests")
    except RuntimeError as exc:
        assert "Node.js executable not found" in str(exc)
    else:
        raise AssertionError("missing Node binary should fail")


def test_selector_html_templates_join_fragments_before_markdown():
    for attempt in attempts_for_url('https://mailchi.mp/example/newsletter'):
        template = build_template(attempt)
        if 'selectorHtml:' in attempt.content_format:
            assert '|join:"\\n\\n"|markdown}}' in template['noteContentFormat']
        else:
            assert template['noteContentFormat'] == attempt.content_format


def test_mailchimp_template_converts_multiple_html_blocks_without_json(tmp_path):
    import json
    import shutil
    import pytest
    from web_clipper_wrapper import DEFAULT_CLIPPER_CLI, run_clipper

    if not DEFAULT_CLIPPER_CLI.exists() or not shutil.which('node'):
        pytest.skip('Local Obsidian Clipper CLI required')
    html = tmp_path / 'page.html'
    html.write_text('''<html><body><nav>Translate Subscribe</nav>
        <div class="mcnTextContent"><h1>Newsletter title</h1></div>
        <div class="mcnTextContent"><p>First paragraph with
        <a href="https://example.com/source">a source</a>.</p></div>
        <div class="mcnTextContent"><p>Second paragraph.</p></div>
        </body></html>''')
    attempt = attempts_for_url('https://mailchi.mp/example/newsletter')[1]
    template = tmp_path / 'template.json'
    template.write_text(json.dumps(build_template(attempt)))
    output = tmp_path / 'article.md'
    run_clipper(clipper_cli=DEFAULT_CLIPPER_CLI, node_bin='node',
                url='https://mailchi.mp/example/newsletter', html_path=html,
                template_path=template, output_path=output)
    body = strip_frontmatter(output.read_text()).strip()
    assert body.startswith('First paragraph with')
    assert '[a source](https://example.com/source)' in body
    assert 'Second paragraph.' in body
    assert 'Translate Subscribe' not in body
    assert markdown_quality(body, min_chars=20, min_words=5).usable
