# Intranet server and API

[Docflow](../README.md) · Run commands from the repository root.

## Local intranet service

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

## Build the local indexes

```bash
python utils/build_browse_index.py --base-dir "$DOCFLOW_BASE_DIR"
python utils/build_reading_index.py --base-dir "$DOCFLOW_BASE_DIR"
python utils/build_done_index.py --base-dir "$DOCFLOW_BASE_DIR"
```

## Start a standalone server

```bash
source ~/.docflow_env
python utils/docflow_server.py --base-dir "$DOCFLOW_BASE_DIR" --host localhost --port 8080
```

Optional full rebuild at startup:

```bash
source ~/.docflow_env
python utils/docflow_server.py --base-dir "$DOCFLOW_BASE_DIR" --rebuild-on-start
```

## Optional LaunchAgent management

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

## Optional remote access

You can expose the local intranet through a private VPN (for example, Tailscale).

## Intranet API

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
