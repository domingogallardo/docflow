# Setup and imports

[Docflow](../README.md) · Run commands from the repository root.

## Configure the library

- `BASE_DIR` comes from environment variable `DOCFLOW_BASE_DIR`.
- Canonical place to set it: `~/.docflow_env`.
- If `DOCFLOW_BASE_DIR` is missing, importing `config.py` fails with a clear error.
- For direct commands from this repo, load your environment first:

```bash
source ~/.docflow_env
```

Recommended `~/.docflow_env` snippet:

```bash
export DOCFLOW_BASE_DIR="$HOME/Documents/Docflow"
export PYTHON_BIN="/absolute/path/to/docflow/.venv/bin/python"
export INTRANET_BASE_DIR="$DOCFLOW_BASE_DIR"
# Optional Obsidian exports
export HIGHLIGHTS_DAILY_DIR="/path/to/Obsidian/Subrayados"
export DONE_LINKS_FILE="/path/to/Obsidian/Leidos.md"
```

Use a fresh directory for a new library. After saving the file, run
`source ~/.docflow_env` and `mkdir -p "$DOCFLOW_BASE_DIR/Incoming"`.

## Requirements

- Python 3.10+
- Core dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Optional for intranet PDF page rendering:

```bash
pip install pymupdf
```

Alternatively, install Poppler tools so `pdfinfo` and `pdftoppm` are available.

Optional for X likes queue:

```bash
python -m playwright install chromium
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

## What gets imported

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

## Ingestion and the shared lock

Run ingestion through `bash bin/docflow.sh` or `bash bin/docflow-captures.sh`.
The [bundled macOS helper](../bin/docflow_lock.sh) shares a single lock at
`~/Library/Logs/remotecontrol/docflow-all.lock` with the daily jobs.
If you also run computer-ops, the helper uses its existing installation at
`~/Programacion/computer-ops/ops/bin/docflow_lock.sh` when available.
Set `DOCFLOW_LOCK_HELPER` to choose another installed copy.

A busy invocation exits 75 before starting work; it must not be reported as a
successful ingestion. The lock covers processing and index rebuilds. Captures
pass descriptor 9 to nested `docflow.sh md`, avoiding a second independent lock.
Cron calls the guarded wrapper without an external lockf. Never unlink the lock
file or reintroduce the old external cron lock without reverting the inner guards.
Direct calls to Python entrypoints/functions do not take this shell-level lock.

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

## PDFs and web articles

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

## iPhone captures

Capture URLs from an iPhone using the `A Docflow` share-sheet/Unread shortcut.
Cron processes its append-only iCloud queue at minute 30 of every hour (Mac local time).
To inspect or process it manually, run `bash bin/docflow-captures.sh --dry-run`
or `bash bin/docflow-captures.sh`. Failed captures stay pending, and completed
captures require an archived Markdown/HTML pair. See
[iPhone capture setup](iphone-captures.md) for installation, status files,
and recovery instructions.

## Direct imports and MCP tools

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
See [ChatGPT library imports](library-import.md) for the receiver workflow.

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

## Reorganize posts by date

```bash
python utils/reorganize_posts_by_date.py --base-dir "$DOCFLOW_BASE_DIR" --dry-run
python utils/reorganize_posts_by_date.py --base-dir "$DOCFLOW_BASE_DIR"
```

## Highlights

Daily highlights report helper:

```bash
python utils/build_daily_highlights_report.py --day 2026-02-13 --output "/tmp/highlights-2026-02-13.md"
```

If a day has no highlights, the helper exits successfully without writing the note.

Daily highlights report runner:

```bash
bash bin/docflow_highlights_daily.sh
```

## Clipboard Markdown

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
