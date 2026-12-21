# Reading and library storage

[Docflow](../README.md) · Run commands from the repository root.

## Intranet capabilities

`utils/docflow_server.py` currently offers:

- Home page with title search and `History`, a recent list of documents explored.
- The optional `Summaries` checkbox expands Home search to existing summaries
  (off by default). Each `term + term` must match the title or summary; terms
  can occur in different fields. It works with the independent `Tweets` toggle.
  Both checkbox choices persist for the browser session.
- Browse / Reading / Done views.
- Existing article summaries appear in a shared preview card in Browse, Reading,
  Done, search results and History: hover a title for 400 ms, hold it on touch,
  or focus it with the keyboard. The card title links to the article; tapping the summary text dismisses the card.
  A normal click/tap opens the document. Moving
  the finger, scrolling, multiple touches or Escape dismiss/cancel the preview.
  On touch devices, summary titles suppress native link callouts and text
  selection so a hold can show the summary. This also covers search result
  folder labels and the preview card under the finger. Scrolling and pinch zoom stay native.
  Desktop right-click and links without a summary keep their native menus.
  Documents without a saved summary have no preview; no AI calls are made.
- Browse marks posts and PDFs in Reading with ⚡ and those in Done with ✅, keeping their usual download-date order.
- Browse hides other document types while they are in Reading or Done.
- A 🐦 at the start of a post title marks a link to a tweet selected in a weekly review.
- Posts 2026 displays saved topic filters at threshold 0.5. Each button appears when it matches at least one visible post. Posts years without assignments show no topic filters.
- Posts shows up to six topic buttons. **Otros** stays visible when there are reviewed posts without assignments. **🎲 Temas** shuffles the available topics while keeping the active filter. **🎲 Artículo** opens a random post from the active filter or the whole year.
- **Todos los temas** expands the full list of topic buttons and disables **🎲 Temas** until the compact view is restored.
- Browse categories other than Posts offer suggested filters, with a dice button to refresh them.
- Reading ordered by latest reading activity: `docflow_last_read` when present, otherwise `reading_at` (newest first).
- Done ordered by `done_at` (newest first).
- Stage transitions from the UI (`Move to Reading`, `Move to Done`, `Back to Browse`, `Reopen to Reading`).
- Per-article actions in the overlay:
  - Context link (`Up to Browse`, `Up to Reading`, `Up to Done`)
  - `PDF` export
  - `MD` export
  - `Rebuild`
  - `Delete`
- `Delete` normally removes both the opened HTML file and its same-stem
  Markdown source. Tweet HTML is special: if its Markdown sibling has
  `source: tweet`, only the HTML is removed; the Markdown is kept as
  `markdown_only`.
- Highlight navigation on article pages when highlights exist (`Jump to highlight`, previous/next controls).
- Article pages remember the last meaningful reading position and resume it on reopen unless the URL already targets an explicit hash/deep link.
- PDF files open in the intranet PDF viewer and resume on the last saved page.
- The Mi Mac shortcut opens `/resume`, which reopens the last visible Docflow page across devices. This includes Home, Browse folders, Reading, Done, articles, and PDF viewers. If that page is unavailable, Docflow opens the most recent saved reading position or its home page.
- PDF ingestion creates same-stem Markdown sidecars with `docflow_pdf_path`, so PDFs can carry reading metadata and participate in Reading order.

### Home history

The home `History` link reads `BASE_DIR/_site/history-index.json`. The index
lists each explored document once, most recent first, using
`BASE_DIR/state/reading_history/` and existing saved reading positions.

An article counts as explored after scrolling more than 24 pixels or 1% of its
scrollable length, even when it returns to the top before the next position
save. Advancing past the first PDF page also counts. Returning to the start
clears the resume position and keeps the document in History.

## Main folders

`BASE_DIR` is expected to contain:

- `Incoming/`
- `Posts/Posts <YEAR>/`
- `Tweets/Tweets <YEAR>/`
- `Podcasts/Podcasts <YEAR>/`
- `Snipd/` (Obsidian sync source)
- `Pdfs/Pdfs <YEAR>/`
- `Images/Images <YEAR>/`
- `_site/` (generated)
- `state/` (generated)

External input files:

- Drop local `.md`, `.pdf`, images, and other source files into `BASE_DIR/Incoming/`.
- In Snipd exports, Docflow keeps the timestamped snip heading and removes the
  duplicate bold title above the summary.
- Snipd snippet titles are converted to sentence case using `gpt-6-luna`,
  sending only the titles in one request per episode. Acronyms and proper names
  retain their capitalization. Only casing changes are accepted; failures leave
  the original titles intact. Headings and the snippet index use the same text,
  existing anchors are preserved, and `podcast_snip_title_case: sentence` prevents
  repeated requests after a successful conversion.
- Snip updates match the episode ID across all podcast year folders.
  Docflow keeps the original path, document identity and last-read metadata.
  Browse orders synced episodes by their latest import date. New episodes
  go into the folder for the import year. The original publication date
  remains in the episode metadata.
- Full Snipd transcript Markdown is detected by its `Episode metadata`,
  `share.snipd.com/episode/...` link, publish date, and `## Transcript`
  section. The `md` target files it under `Podcasts/Podcasts <YEAR>/` as
  `<Show> - <Episode title> - Transcripción`, generates the paired HTML, and
  leaves both file dates at the Docflow processing time. The episode date is
  retained separately in `podcast_publish_date`.
- URL queue: `BASE_DIR/Incoming/links.txt`
  - The `urls` step downloads each URL as Markdown into `Incoming/`.
  - A repeated redirect link reuses its staged clip or its existing archived Markdown/HTML pair when the original URL matches exactly.
  - Successful URLs are removed from `links.txt` and recorded in `processed_history.txt`.
  - Failed URLs stay queued and append timestamped diagnostics to `links_failed.txt`.
  - The `tweets` step appends article links discovered in downloaded tweets so they can be clipped by the `urls` step.

## Markdown metadata

Markdown outputs keep a canonical YAML front matter block. Existing source
fields are preserved, and docflow adds derived fields where available.

Common fields:

- `docflow_id`: stable UUID persisted in the Markdown front matter and mirrored
  into the generated HTML.
- `docflow_markdown_path`, `docflow_html_path`, and `docflow_pdf_path`:
  reciprocal paths, relative to `BASE_DIR` when available, linking each
  Markdown file to its generated HTML or associated PDF pair.
- `docflow_render_status`: whether the Markdown has a generated HTML pair
  (`paired_html`) or is intentionally stored as Markdown only (`markdown_only`).
- `source`: logical source preserved from the pipeline (`tweet`, `podcast`,
  a URL, etc.).
- `title`: detected, extracted, or generated title.
- `source_url`: canonical source URL when the item has one.
- `docflow_source_type`: normalized type (`markdown`, `web`, `tweet`,
  `podcast`, or `pdf`).
- `docflow_post_url`: original post/article URL for web posts and tweet
  articles. When possible, docflow infers web post URLs from the first HTTP(S)
  link in the clipped Markdown body.
- `docflow_original_published_at`: original publication date/time discovered
  from the saved article URL, when available.
- `docflow_original_published_source`: where the original publication date was
  found, such as JSON-LD, HTML meta tags, `<time>`, early visible article text,
  or the URL path.
- `docflow_ingested_at`: UTC timestamp for when docflow incorporated the item.
  This is present for newly ingested items; older migrated/normalized posts may
  omit it when no real ingest timestamp is known.
- `docflow_html_generated_at`: UTC timestamp for when docflow generated the
  associated HTML.
- `docflow_body_chars` and `docflow_word_count`: body-only Markdown statistics.
- `docflow_last_read`: latest persisted reading activity timestamp when the
  reader has saved a meaningful resume position and updates the Markdown pair.
- `docflow_summary`: summary generated by `gpt-6.1-terra` in the detected content
  language for processed Markdown content, except tweets. Summaries prioritize
  concrete details, technical names, tools, mechanisms, numbers and dates over
  generic phrasing. They aim for 430–500 characters without padding sparse input,
  use medium verbosity and low reasoning effort, and are capped at 500 characters.
  Input is limited to 1,200 words and 5,000 bytes; the response budget is 2,048
  tokens including reasoning. Existing summaries are retained without regeneration.

Source-specific fields:

- URL clipping: `docflow_extractor`, `docflow_extraction_attempt`,
  `docflow_final_url`, `docflow_original_url`, and
  `docflow_removed_data_images`.
- Podcasts: `podcast_show`, `podcast_episode_title`,
  `podcast_publish_date`, `podcast_export_date`, and
  `podcast_content_type` (`transcript` for full Snipd transcripts).
- Tweets: `tweet_url`, `tweet_id`, `tweet_author`, `tweet_author_name`,
  `tweet_capture_source`, `tweet_content_type`, `tweet_posted_kind`,
  `tweet_thread`, `tweet_thread_count`, `tweet_reply_to_url`,
  `tweet_reply_context_included`, `tweet_conversation_count`,
  `tweet_link_card_domain`, `tweet_link_card_title`,
  `tweet_link_card_description`, `tweet_link_card_image`,
  `tweet_link_card_url`, `tweet_consolidated_url`, and
  `tweet_consolidated_anchor`.

Supported fields are also exported to generated HTML as `docflow-*` meta tags
where relevant, for example `docflow-source-url`, `docflow-html-generated-at`,
or `docflow-tweet-id`.

## Post folder dates

Post folders represent the year Docflow should file the article under, using
this effective-year rule:

1. Use the year from `docflow_ingested_at` when it exists. This preserves the
   real download/incorporation year for newly processed posts.
2. Otherwise use the year from `docflow_original_published_at` when it exists.
   This lets migrated posts without a real ingest timestamp leave fallback
   folders such as `Posts 1990` and move to the best-known article year.
3. Otherwise keep the post in its current `Posts YYYY` folder.

Do not use `docflow_html_generated_at` for folder placement; it is only a
technical generation timestamp.

Year browse pages group posts by month using the same effective date rule.
`Posts 1990` is treated as an unknown-date holding folder, so it is rendered as
a flat list without month headings.

## Date metadata lifecycle

Newly downloaded or newly processed Markdown gets `docflow_ingested_at` during
metadata enrichment. This is the authoritative timestamp for when Docflow
incorporated the item.

New URL downloads also try to set `docflow_original_published_at` and
`docflow_original_published_source` during clipping, using the already fetched
HTML first and then the first Markdown body lines before falling back to dates
embedded in the URL path.

After clipping new article URLs or manually correcting original publication
dates, run `utils/reorganize_posts_by_date.py` to apply the folder rule above,
then rebuild the intranet indexes.

## Posts 2026 topic classifier

To select the topics for another year, follow the [annual topic selection guide](seleccion-temas-posts.md). It includes the sampling method, the editorial decisions for 2026, and a reusable prompt.

Run from the repository with the existing Docflow API configuration loaded:

```sh
source ~/.docflow_env
"$PYTHON_BIN" -m utils.classify_post_topics_2026 --pilot
```

The pilot uses a fixed, month-stratified sample of 100 posts. To resume the
remaining Browse → Posts 2026 articles and rebuild and verify the index afterward:

```sh
bash bin/classify-post-topics-2026.sh
```

Reading and Done items are excluded. Each request sends the post title and available summary as shared
input and evaluates the predicates from `docs/temas-posts-2026.md` with
`gpt-6-luna`. A validated result is saved atomically after each request.
Rerun the same command after an interruption or an API quota error. API refusals
are recorded separately and left outside the topic filters. The terminal shows
the result of each article at threshold 0.5 and the final index check. Updated titles, summaries or
catalog questions invalidate the corresponding saved results. Each threshold
(0.5 and 0.7, inclusive) keeps up to three topics with the highest
probabilities. An empty list records a completed review with no topic.

The Markdown ingestion step automatically classifies newly archived Posts 2026
before the Browse rebuild. A temporary classification failure leaves the post
available and queued for the next Markdown run. The selectors and descriptions
come from the same catalog as the annual classifier.

## Local state files

All state is stored under `BASE_DIR/state/`:

- `last_page.json`: the last page shown to the user and its visit timestamp.
- `reading.json`: per-path `reading_at` timestamp.
- `done.json`: per-path `done_at` timestamp and optional transition metadata copied on `to-done`:
  - `reading_started_at` (from `reading_at` when moving from Reading to Done)
- `highlights/<sha256-prefix>/<sha256>.json`: canonical per-document highlight payloads, including per-highlight `created_at` timestamps and document `updated_at`.
- `reading_positions/<sha256-prefix>/<sha256>.json`: canonical per-document reading-position payloads (`scroll_y`, `max_scroll`, `progress`, viewport/document height metadata, and PDF `page` / `page_count` metadata).
- `reading_history/<sha256-prefix>/<sha256>.json`: the latest recorded exploration for each document.
- `content_filter_vocab.json`: editable vocabulary for search suggestions and automated filters outside Posts.
- `content_filter_cache.json`: generated cache for automated filters outside Posts.
- `post_topics_2026.json`: Decisions probabilities, threshold assignments and API usage keyed by the real library-relative paths of classified Browse posts.
- `post_topics_2026_pending.json`: newly ingested posts awaiting classification after an interruption or API failure.
