# Docflow

Docflow collects articles, X threads, podcast clips, Markdown notes, PDFs and
images in a local library. Search the intranet, save items to **Reading**,
highlight passages and pick up where you left off.

![Docflow processes incoming documents for the local intranet and archives Snipd clips daily via Obsidian. Each Monday at 03:00, Terra shortlists up to 200 posts from a weighted sample of 50 X accounts, Sol ranks 50, and Playwright verifies the Likes.](docs/images/docflow-architecture.webp)

### Weekly X review

Every Monday at 03:00 Madrid time, a macOS LaunchAgent starts the review of
the previous week. Python filters the weighted sample locally. GPT-6.1 Terra
shortlists up to 200 posts, then GPT-6.2 Sol ranks 50 and writes Spanish
summaries. Playwright verifies each Like on X, targeting the last post in a
same-author thread. The regular Docflow import archives the liked posts later.

### How podcast clips reach Browse

Save a clip in Snipd. While the vault is open, Snipd Official syncs one note
per episode to `Snipd/` in Obsidian. At **23:45 Madrid time**, Docflow checks
for clips saved today or yesterday and updates the complete episode in
**Browse → Podcasts**. If you finish an episode the next day and save another
clip, the same entry gains the new clip and appears under the latest download date.

[Set up the daily import or preview pending episodes](#daily-snipd-import)

## Current functionality

- Single local source of truth: `BASE_DIR` (resolved from `DOCFLOW_BASE_DIR`, typically in `~/.docflow_env`).
- Static site output under `BASE_DIR/_site`.
- Local workflow state under `BASE_DIR/state`.
- Markdown and PDF ingestion reads files from `BASE_DIR/Incoming/`.
- URL ingestion reads `BASE_DIR/Incoming/links.txt`, downloads articles as Markdown, and leaves failed URLs queued for retry.
- Tweet ingestion also extracts the main external article link from each downloaded tweet/thread and queues it for the Web Clipper.
- Image ingestion moves files into the yearly folder and, when `OPENAI_API_KEY` is configured, renames them with an AI-generated descriptive filename before rebuilding the gallery.
- AI models: `gpt-6.1-terra` writes document summaries; `gpt-6-luna` handles
  language detection, Markdown titles, descriptive image filenames, and snip
  title casing. Existing titles, summaries, and image filenames are retained.
  Markdown titles start with a 512-token response budget, including reasoning.
  Incomplete AI responses are rejected before reading their text; token-limit
  responses are retried with twice the budget, up to six attempts. If retries
  fail, title generation leaves the original filename in place.

### Local intranet service

- `utils/docflow_server.py` serves the intranet at `http://localhost:8080` by default.
- HTTP requests require the loopback Host with the listening port. When using a
  private reverse proxy, configure its exact origin with
  `--public-origin https://your-host` (or `DOCFLOW_PUBLIC_ORIGIN`);
  the central Mac launcher sets it.
  POST/PUT actions require `application/json` bodies of at most 2 MiB and reject
  foreign Origin headers and cross-site browser requests. Local JSON clients
  without Origin remain supported. These checks complement private network
  access; they do not authenticate callers or make public exposure appropriate.
- It serves generated `_site` pages plus raw library content under
  `/incoming/raw/...`, `/posts/raw/...`, `/tweets/raw/...`, `/pdfs/raw/...`,
  `/images/raw/...`, `/podcasts/raw/...`, and `/files/raw/...`.
- When serving archived HTML from `Posts/`, the server links
  `utils/static/article-reading/article.css` and serves it alongside Inter
  Variable and its license. Typography updates require no reprocessing of
  archived documents or regeneration of the site assets.
- Home, Browse, Reading, and Done use the same local Inter Variable faces
  through a separate stylesheet that keeps the listings' compact type scale.
- PDFs listed in the intranet open through the reader route
  `/pdfs/view/...`; `/pdfs/raw/...` remains the raw PDF route.
- The current personal deployment can run that server from a LaunchAgent, but
  the LaunchAgent plist and other machine-specific schedulers are not part of
  this repository.

### Intranet capabilities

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

### Intranet API

Documented and currently available endpoints:

- `POST /api/to-reading`
- `POST /api/to-done`
- `POST /api/to-browse`
- `POST /api/reopen`
- `POST /api/delete`
- `POST /api/rebuild`
- `POST /api/rebuild-file`
- `POST /api/last-page`
- `GET /api/export-pdf?path=<rel_path>`
- `GET /api/export-markdown?path=<rel_path>`
- `GET /api/pdf-page?path=<rel_path>&page=<number>`
- `GET /api/highlights?path=<rel_path>`
- `PUT /api/highlights?path=<rel_path>`
- `GET /api/reading-position?path=<rel_path>`
- `PUT /api/reading-position?path=<rel_path>`

`GET /api/export-markdown` returns the Markdown as an HTTP attachment with an explicit `.md` filename in both `filename` and `filename*`.

If `DONE_LINKS_FILE` is set, a `POST /api/to-done` transition on the canonical
`DOCFLOW_BASE_DIR` appends a Markdown link entry to that file.

### Local state files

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

#### Posts 2026 topic classifier

To select the topics for another year, follow the [annual topic selection guide](docs/seleccion-temas-posts.md). It includes the sampling method, the editorial decisions for 2026, and a reusable prompt.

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

#### Home History semantics

The home `History` link reads `BASE_DIR/_site/history-index.json`. The index
lists each explored document once, most recent first, using
`BASE_DIR/state/reading_history/` and existing saved reading positions.

An article counts as explored after scrolling more than 24 pixels or 1% of its
scrollable length, even when it returns to the top before the next position
save. Advancing past the first PDF page also counts. Returning to the start
clears the resume position and keeps the document in History.

### Main folders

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

### Markdown metadata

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

### Post folder dates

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

### Date metadata lifecycle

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

## Operation and maintenance

### BASE_DIR location

- `BASE_DIR` comes from environment variable `DOCFLOW_BASE_DIR`.
- Canonical place to set it: `~/.docflow_env`.
- If `DOCFLOW_BASE_DIR` is missing, importing `config.py` fails with a clear error.
- For direct commands from this repo, load your environment first:

```bash
source ~/.docflow_env
```

Recommended `~/.docflow_env` snippet:

```bash
export DOCFLOW_BASE_DIR="/path/to/BASE_DIR"
export INTRANET_BASE_DIR="$DOCFLOW_BASE_DIR"
export HIGHLIGHTS_DAILY_DIR="/path/to/Obsidian/Subrayados"
export DONE_LINKS_FILE="/path/to/Obsidian/Leidos.md"
```

### Requirements

- Python 3.10+
- Core dependencies:

```bash
pip install requests beautifulsoup4 markdownify openai pillow pytest markdown scikit-learn
```

Optional for intranet PDF page rendering:

```bash
pip install pymupdf
```

Alternatively, install Poppler tools so `pdfinfo` and `pdftoppm` are available.

Optional for X likes queue:

```bash
pip install "playwright>=1.55"
playwright install chromium
```

Optional for URL-to-Markdown clipping:

```bash
# Requires Node.js and a local Obsidian Web Clipper checkout.
mkdir -p "$HOME/Repos-Github"
git clone https://github.com/obsidianmd/obsidian-clipper.git \
  "$HOME/Repos-Github/obsidian-clipper"
cd "$HOME/Repos-Github/obsidian-clipper"
npm install
npm run build

export DOCFLOW_OBSIDIAN_CLIPPER_CLI="$HOME/Repos-Github/obsidian-clipper/dist/cli.cjs"
```

docflow uses that `dist/cli.cjs` path by default when the Web Clipper checkout
lives under `$HOME/Repos-Github/obsidian-clipper`. Set
`DOCFLOW_OBSIDIAN_CLIPPER_CLI` when the checkout lives somewhere else.

Before clipping, Docflow removes navigation, forms, sharing/bookmark/comment
controls and decorative inline SVGs. This prevents interface icons from becoming
oversized article illustrations or inflating word counts. Editorial SVG diagrams,
photos, captions and videos remain available to the extractor.
Docflow also removes reader discussion threads with recognizable HTML markup,
including WordPress comment sections such as those on Eureka, before extracting
the article. Editorial headings and sections are kept based on their markup,
regardless of whether their text mentions comments.
Duplicate `noscript` image fallbacks alongside responsive photos are removed
before extraction, preventing two sizes of the same photo from appearing in the
saved article. Images available only through a fallback are retained.
For App Store stories, Docflow resolves Apple's placeholder images to the
artwork URLs supplied in the page's responsive image markup.
Inline `data:image` video posters are removed without dropping the video or its
source URLs. Quality validation ignores image-data strings inside code examples,
while still rejecting actual inline image payloads. Hugging Face blog fallback
extraction targets the article body to avoid author avatars and comments.
By default, the clipper requires at least 200 characters and 40 words in the
Markdown body, excluding front matter. The CLI accepts `--min-chars` and
`--min-words` to override these minimums for a run.
For Medium profiles and publications hosted on `medium.com`, Docflow first
looks for the exact article in the public RSS feed. It uses the full feed
content with its images and captions when available and falls back to clipping
the web page when the feed is unavailable or contains no usable full article.

### Manual quick start

1. Configure environment variables (as needed):

```bash
export OPENAI_API_KEY=...
export DOCFLOW_BASE_DIR="/path/to/BASE_DIR"
export TWEET_LIKES_STATE="$HOME/.secrets/docflow/x_state.json"
export TWEET_LIKES_URL=https://x.com/<user>/likes
export TWEET_LIKES_MAX=50
export TWEET_POSTS_URL=https://x.com/<user>
export TWEET_POSTS_MAX=50
export TWEET_REPLIES_URL=https://x.com/<user>/with_replies
export TWEET_REPLIES_MAX=50
export HIGHLIGHTS_DAILY_DIR="/path/to/Obsidian/Subrayados"
export DONE_LINKS_FILE="/path/to/Obsidian/Leidos.md"
```

Keep `TWEET_LIKES_STATE` outside the repo so cleanup operations do not delete it.
When a liked thread starts as a reply to another author, the downloaded thread
includes that external parent tweet first and preserves its author attribution.
If `TWEET_POSTS_URL` is set, the tweet pipeline also downloads your published tweets, reposts, and replies and tags them separately from likes. Replies are read from `TWEET_REPLIES_URL`, or from `<TWEET_POSTS_URL>/with_replies` when that variable is unset.
The replies scan stops after 20 scrolls without new tweet IDs or additional
visible articles, or after 30 scrolls in total. Repeated response payloads do
not count as progress. It logs progress every five scrolls and warns when the
total limit is reached, since that scan may be incomplete. Responses from the
last scroll are parsed before stopping.
It reads replies from X's `UserRepliesTimeline` operation (also recognizing
`UserTweetsAndReplies`). If no replies payload arrives, it reports an
unverified scan instead of claiming that there are no new replies.

The fixed-corpus weekly X review uses a re-entrant state file under
`BASE_DIR/state/x_weekly/`. Collection, editorial selection, and idempotent
liking are separate commands:

```bash
# Scheduled entry point (Monday 03:00 local time, com.domingo.docflow.x-weekly)
bin/docflow_x_weekly.sh

# Individual stages for manual operation
python utils/x_weekly_review.py plan --start 2026-08-10
python utils/x_weekly_review.py collect --start 2026-08-10
python utils/x_weekly_review.py prescreen /path/to/2026-W33.json
python utils/x_weekly_review.py review-pool /path/to/2026-W33.json --offset 0 --limit 80
python utils/x_weekly_review.py select /path/to/2026-W33.json /path/to/selection.json
python utils/x_weekly_review.py apply /path/to/2026-W33.json
python utils/x_weekly_review.py status /path/to/2026-W33.json
```

The scheduled script loads `~/.docflow_env` and uses `python3` by default.
Set `PYTHON_BIN` in that file to select the interpreter with Docflow's
dependencies, for example `export PYTHON_BIN="$HOME/.venvs/docflow/bin/python"`.
Use an absolute path for launchd, which may have a different PATH.

The weekly run uses GPT-6.1 Terra to shortlist up to 200 posts and GPT-6.2
Sol to rank the final 50 and write Spanish summaries. Both prompts reflect
the author's reading interests and serve as working examples. To tailor the
topics and editorial criteria, edit `SCREEN_PROMPT` and `EDITOR_PROMPT` in
[`utils/x_weekly_review.py`](utils/x_weekly_review.py) before starting a new week.
Keep the ID and output format requirements in both prompts.

The private corpus is read from `BASE_DIR/state/x_weekly/corpus.json`. It must
contain exactly 50 objects with `handle` and an integer `weight` from 1 to 100;
the file stays outside the repository.

`collect` and `apply` open a visible Chromium window using the session from
`TWEET_LIKES_STATE`. Run them from a logged-in macOS desktop session.

`review-pool` reads a completed checkpoint and prints only sampled candidates
grouped by author. The local filter removes duplicate text, selected promotional
and locked posts, and posts under five words without a recognized link.
If fewer than 50 remain, it uses the whole sample. Before selection, prescreen sends compact posts and author handles to
GPT-6.1 Terra with low reasoning effort in batches of 70 using OPENAI_API_KEY.
It saves scores after each batch and keeps up to 200 posts. Rerun prescreen
to resume. Samples of at most 200 local rows skip API calls. Short IDs
(R1, R2, ...) refer to the local rows and may have gaps after screening. Copy these strings into the selection JSON
for that same completed week. Keep the checkpoint fixed between review and
selection. The select command resolves them to X IDs before recording the
ranking. Use `--full` for the entire sample with real X IDs. Each row includes
the captured text and an asterisk if truncated. Advance `--offset`
by the number of rows returned to read the next page. The command leaves the
checkpoint untouched and rejects a failed collection or a pool below 50.

The selection JSON must contain exactly 50 objects with `id`, `summary`, and
`topic`. Collection creates a deterministic weighted review pool: weight 100
includes every candidate, while lower weights introduce reproducible sampling
based on the ISO week and tweet ID. Both collection and liking retry uncertain
operations, persist atomic checkpoints, and stop early after repeated failures.
The helper only marks the selected tweets as likes; it does not run the docflow
pipeline or write documents to `Incoming`. The regular tweet queue downloads
those new likes later. When a selected tweet belongs to a same-author thread,
the helper marks the last tweet in that reply chain so regular ingestion can
recover the complete thread.

`apply` reuses an authenticated Chrome context, with a fresh page per attempt.
Actions are spaced by 12 seconds; transient retries wait 30 seconds (doubling
for additional attempts). After repeated failures or HTTP 429, it waits three
minutes and makes at most one automatic recovery pass over unconfirmed items.
An interrupted cooldown is saved as `application.retry_not_before` and honored
by the next invocation. Exhausted recovery also sets a three-minute cooldown.
Login/account challenges, CAPTCHA and HTTP 401/403 stop the batch immediately.

Only an article containing the exact target status link can be clicked. Missing
thread detail stops that attempt rather than assuming the anchor is the final
thread tweet. A click without confirmation remains `uncertain`; the next attempt
checks whether the target is already liked before attempting any click. Only
`liked` and `already_liked` count as confirmed. Failures keep their phase, error
category and relevant HTTP status/path in the checkpoint, plus a local screenshot
under `state/x_weekly/<WEEK>-diagnostics/`. Diagnostics exclude request headers,
cookies and URL query strings. These are local technical files, not documents
for ingestion. No browser automation can guarantee that X remains available;
`status` must still report 50 confirmed Likes before the run is successful.

After tweet ingestion, the pipeline resolves the latest saved weekly selection
to an explicit downloaded-file manifest (`state/x_weekly/<WEEK>-downloads.json`).
It matches selected IDs or their recorded thread Like targets against source
metadata, never by download date or mentions in the body. Partial batches are
reserved even if X has not confirmed every Like; Like status does not determine
membership or whether an already downloaded file can be consolidated. Missing
selected captures are added to the normal tweet retry queue, including when the
tweet never appeared in recent Likes. Batches resume on subsequent pipeline runs. Once all 50
selected IDs are represented, the existing consolidation renderer produces
`Tweets semana <WEEK>.md` and `.html` in the saved editorial order. A shared
downloaded thread appears once;
X articles stay in Posts and are linked from the weekly document. These source
files are excluded from daily consolidation. Other tweets keep the daily flow.
New X articles and external articles from selected tweets or their captured
threads receive 🐦 in the display title when archived in Posts. The prefix
keeps the existing publication date and is stored separately from the filename.

To retry the saved liked-tweet queue without scanning X timelines, run
`bash bin/docflow.sh tweets --retry-only`. This uses the shared ingestion lock and
runs the weekly consolidation after archiving the recovered tweets. Authenticated
tweet downloads use a visible Chromium window. A login wall, CAPTCHA or rejected
session stops the run and leaves the remaining URLs queued.

To inspect or explicitly consolidate a saved weekly selection:

```bash
source ~/.docflow_env
python -m utils.build_daily_tweet_consolidated --weekly-state "$DOCFLOW_BASE_DIR/state/x_weekly/2026-W40.json" --dry-run
python -m utils.build_daily_tweet_consolidated --weekly-state "$DOCFLOW_BASE_DIR/state/x_weekly/2026-W40.json"
```

Re-running an unchanged, complete manifest leaves its consolidated files alone.
When a missing download becomes available, the weekly manifest is resolved again.

2. Run the processing pipeline:

```bash
python process_documents.py all --year 2026
```

For normal local use, prefer the wrapper because it also rebuilds the intranet
indexes after a successful run:

```bash
bash bin/docflow.sh all --year 2026
```

To process only PDFs already present in `Incoming/`, use the matching target:

```bash
bash bin/docflow.sh pdfs --year 2026
```

To download article URLs as Markdown into `Incoming/`, add URLs to
`$DOCFLOW_BASE_DIR/Incoming/links.txt` and run the URL target:

```bash
bash bin/docflow.sh urls
```

Successful URLs are removed from `links.txt` and added to
`Incoming/processed_history.txt`. Failed URLs stay in `links.txt` for retry,
with timestamped error details appended to `Incoming/links_failed.txt`.
The full `all` pipeline runs tweets before URLs, so article links discovered
while downloading tweets are picked up by the Web Clipper in the same run.
Explicit target order is still respected, so run `tweets urls` if you want this
behavior in a selective command.

You can also pass URLs directly:

```bash
bin/urlclip "https://example.com/article"
```

HTML selector fallbacks join the Clipper's JSON array of HTML fragments before
converting it to Markdown. Mailchimp newsletter fallbacks select `.mcnTextContent`
blocks to exclude the archive toolbar; invalid JSON-like output is still rejected.

`bin/urlclip` is a low-level downloader for one-off tests; the queue bookkeeping
(`links.txt`, `processed_history.txt`, and `links_failed.txt`) is handled by the
`urls` pipeline target.

Capture URLs from an iPhone using the `A Docflow` share-sheet/Unread shortcut.
Cron processes its append-only iCloud queue at minute 30 of every hour (Mac local time).
To inspect or process it manually, run `bash bin/docflow-captures.sh --dry-run`
or `bash bin/docflow-captures.sh`. Failed captures stay pending, and completed
captures require an archived Markdown/HTML pair. See
[iPhone capture setup](docs/iphone-captures.md) for installation, status files,
and recovery instructions.

To archive a single article immediately, run
`bash bin/docflow.sh --article-url 'https://example.com/article'`. The command
uses the shared Docflow lock, converts only the requested article, verifies the
archived Markdown and HTML, and refreshes the intranet indexes. It does not
write to `links.txt` or the iCloud capture queue.

The private stdio MCP in `docflow_mcp.py` exposes this operation as
`guardar_articulo(url)`. Install `requirements-mcp.txt` in a dedicated Python
virtual environment and run the server with that interpreter. The pipeline
still uses `PYTHON_BIN` and `DOCFLOW_BASE_DIR` from `~/.docflow_env`.

For a direct PDF download, use `guardar_pdf(url, titulo=None)` in the MCP or
`bash bin/docflow.sh --pdf-url --title 'My PDF title' 'https://example.com/report.pdf'`.
Docflow archives the PDF and its Markdown sidecar, then returns its intranet viewer
path. Omitting the title uses the download filename or the URL. Saving the same
URL again returns the existing document and its title.

Both MCP save tools also accept an exact private ChatGPT library file URL.
`guardar_articulo` imports Markdown and `guardar_pdf` imports PDF. They return
a queued `request_id`; `consultar_importacion(request_id)` checks the actual
archive outcome. A dedicated local Codex conversation downloads the original
file through the authenticated ChatGPT browser and invokes the locked pipeline.
See [ChatGPT library imports](docs/library-import.md) for the receiver workflow.

For either direct URLs or library files, pass `leyendo=true` to either MCP save
tool to put the document in Reading immediately after archival. The default is
`false`. When a document already exists, an explicit `leyendo=true` moves the
existing entry to Reading without creating another document. The successful
result includes `stage: reading`.

`buscar_articulos(consulta, anio=None, limite=10, tipo="articulos")` searches the Home index for
all query words in titles and summaries, ignoring case and accents and favoring title matches.
Select `tipo="podcasts"`, `tipo="pdf"` or `tipo="todos"` (all three categories).
It returns the document type, title, summary excerpt, current stage, last recorded reading,
ingest date, and Tailscale URL. Set the HTTPS origin in
`DOCFLOW_TAILSCALE_BASE_URL` in `~/.docflow_env`.
`leer_articulo(referencia, desde=0)` accepts a returned route or Docflow URL
and returns the archived Markdown body in segments with a continuation offset.
Both queries are read-only.

3. Build local intranet pages manually:

```bash
python utils/build_browse_index.py --base-dir "$DOCFLOW_BASE_DIR"
python utils/build_reading_index.py --base-dir "$DOCFLOW_BASE_DIR"
python utils/build_done_index.py --base-dir "$DOCFLOW_BASE_DIR"
```

4. Reorganize post folders using the effective date rule:

```bash
python utils/reorganize_posts_by_date.py --base-dir "$DOCFLOW_BASE_DIR" --dry-run
python utils/reorganize_posts_by_date.py --base-dir "$DOCFLOW_BASE_DIR"
```

5. Run the intranet server manually (mainly for troubleshooting):

```bash
source ~/.docflow_env
python utils/docflow_server.py --base-dir "$DOCFLOW_BASE_DIR" --host localhost --port 8080
```

Optional full rebuild at startup:

```bash
source ~/.docflow_env
python utils/docflow_server.py --base-dir "$DOCFLOW_BASE_DIR" --rebuild-on-start
```

### Optional LaunchAgent management

The personal deployment can manage the intranet server through a LaunchAgent
named `com.domingo.docflow.intranet`. The plist is maintained outside this
repository; when it is installed, restart it with:

```bash
launchctl kickstart -k "gui/$(id -u)/com.domingo.docflow.intranet"
```

Useful status checks:

```bash
launchctl print "gui/$(id -u)/com.domingo.docflow.intranet" | rg 'state =|pid =|last exit code ='
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8080/
```

If a LaunchAgent is not loaded yet in a new environment:

```bash
launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/com.domingo.docflow.intranet.plist
```

### Manual runners

Full document ingestion runner:

```bash
bash bin/docflow.sh all
```

Behavior:

- Loads `~/.docflow_env` if present.
- Runs `process_documents.py` with your arguments (`all` for full ingestion).
- Rebuilds intranet browse/reading/done pages when processing succeeds.

Optional override:

```bash
INTRANET_BASE_DIR="/path/to/base" bash bin/docflow.sh all
```

Dedicated daily tweet consolidation runner:

```bash
bash bin/docflow_tweet_daily.sh
```

Behavior:

- Loads `~/.docflow_env` if present.
- Runs `bin/build_tweet_consolidated.sh --yesterday --capture-source all`.
- Rebuilds intranet browse/reading/done pages when consolidation succeeds.

Tweet queue from likes feed (and optionally your published tweets/reposts/replies if `TWEET_POSTS_URL` is configured):

```bash
python process_documents.py tweets
```

When tweets are downloaded, docflow scans each captured tweet block for the
first external article-like URL and appends it to `Incoming/links.txt`. It
ignores X/Twitter URLs, `t.co`, tweet media, and quoted-tweet bodies, and skips
URLs already queued or present in `processed_history.txt`. In the full `all`
pipeline, those queued links are downloaded immediately because `tweets` runs
before `urls`.

One-time browser state creation:

```bash
python utils/create_x_state.py --state-path "$HOME/.secrets/docflow/x_state.json"
```

Daily consolidated tweets helper:

```bash
bash bin/build_tweet_consolidated.sh
bash bin/build_tweet_consolidated.sh --capture-source posted
bash bin/build_tweet_consolidated.sh --capture-source all
bash bin/build_tweet_consolidated.sh --day 2026-02-13
bash bin/build_tweet_consolidated.sh --day 2026-02-13 --capture-source posted
bash bin/build_tweet_consolidated.sh --all-days
bash bin/build_tweet_consolidated.sh --all-days --capture-source all
bash bin/build_tweet_consolidated.sh --all-days --cleanup-existing
```

By default, `bin/build_tweet_consolidated.sh` builds liked-tweet consolidations (`Tweets YYYY-MM-DD`).
Use `--capture-source posted` to build published/reposted/reply-tweet consolidations (`Tweets posted YYYY-MM-DD`),
or `--capture-source all` to process both families in one run.

By default, daily grouping for tweet source files uses a local rollover hour at `03:00`
to include just-after-midnight downloads in the previous day. Override with
`DOCFLOW_TWEET_DAY_ROLLOVER_HOUR` (`0`-`23`) when needed.

Each entry in a daily consolidated tweet HTML has a stable anchor, preferably
`tweet-<tweet_id>`. Source tweet Markdown gets `tweet_consolidated_url` pointing
to `/tweets/raw/.../<consolidated>.html#<anchor>` and
`tweet_consolidated_anchor` with the anchor id. These fields are kept in the
Markdown source so future search/index features can surface tweet Markdown and
open the reader at the consolidated entry.

`--cleanup-existing` removes source tweet `.html` files for consolidated days and keeps source `.md`.
Markdown sources whose HTML is removed are marked as `docflow_render_status: markdown_only`
and have stale `docflow_html_path` removed without changing their `mtime`. Tweet HTML files
already in Reading or Done are kept with their existing state and highlights.

Daily highlights report helper:

```bash
python utils/build_daily_highlights_report.py --day 2026-02-13 --output "/tmp/highlights-2026-02-13.md"
```

If a day has no highlights, the helper exits successfully without writing the note.

Daily highlights report runner:

```bash
bash bin/docflow_highlights_daily.sh
```

Clipboard Markdown helper:

```bash
bin/mdclip
```

Behavior:

- Reads HTML from clipboard when available (`pbpaste -Prefer html`, then macOS pasteboard fallbacks).
- Converts to Markdown and removes extra blank lines between list items.
- Writes cleaned Markdown back to clipboard by default.

Useful flags:

```bash
bin/mdclip --print
bin/mdclip --no-copy
bin/mdclip --from-stdin --no-copy --print < /path/to/input.html
```

Keyboard shortcut bindings (for example `cmd+shift+L`) are configured outside this repo (Shortcuts/automation tool). The versioned command to invoke is `bin/mdclip`.

## Tests

Run all tests:

```bash
pytest -v
```

Targeted example:

```bash
pytest tests/test_docflow_server.py -q
```

## Optional remote access

You can expose the local intranet through a private VPN (for example, Tailscale).

## Operational ingestion concurrency (2026-10-31)

Use `bash bin/docflow.sh ...` and `bash bin/docflow-captures.sh` for ingestion.
These wrappers, central `docflow_all.sh`, imports and daily wrappers share
`~/Library/Logs/remotecontrol/docflow-all.lock` through the operational helper in
`/Users/domingo/Programacion/computer-ops/ops/bin/docflow_lock.sh`.
A busy invocation exits 75 before starting work; it must not be reported as a
successful ingestion. The lock covers processing and index rebuilds. Captures
pass descriptor 9 to nested `docflow.sh md`, avoiding a second independent lock.
Cron calls the guarded wrapper without an external lockf. Never unlink the lock
file or reintroduce the old external cron lock without reverting the inner guards.
Direct calls to Python entrypoints/functions do not take this shell-level lock.

### Daily Snipd import

[Snipd Official for Obsidian](https://support.snipd.com/en/articles/12750692-sync-your-snips-to-obsidian)
syncs all snips hourly while the vault is open. Keep the default episode
and snip templates and the `Snipd` folder separate from `Incoming` and
`Podcasts`. Docflow reads one note per episode and stages a copy in
`Incoming`. The iCloud Downloads importer skips manual snip exports.

At 23:45 Madrid time, `computer-ops/ops/bin/docflow_snipd_daily.sh` selects
notes whose `last_snip_date` falls today or yesterday. It extends the window
after a missed run. A saved snip is required to detect listening activity.
The normal podcast processor renders the entire episode with a cover, linked
index, playback links and speaker-labelled transcripts.

Docflow skips unchanged notes and checks that previously synced snips are
present before replacing an episode. Older phone exports use different clip
IDs, so Docflow updates them only when the number of snips increases.
Existing show notes are retained when the new note omits them.

Preview the last two days, then run the same import through the shared lock:

```bash
source "$HOME/.docflow_env"
python3 snipd_sync.py "$DOCFLOW_BASE_DIR/Snipd" --last-days 2
bash bin/docflow.sh --snipd-sync "$DOCFLOW_BASE_DIR/Snipd" --last-days 2
```

Omit `--last-days` to check the full vault.
