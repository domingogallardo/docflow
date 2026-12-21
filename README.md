# Docflow

Docflow is a personal reading library for macOS. Save a web article, a PDF,
a thread on X or a podcast clip, then find it again in one searchable web
interface. Your files, highlights and reading positions live in a folder you
control.

| If you want to… | Start here |
| --- | --- |
| Run a personal library on your Mac | [Install Docflow](#run-docflow-on-macos) · [Download ZIP](https://github.com/domingogallardo/docflow/archive/refs/heads/main.zip) |
| Connect an AI assistant | [Use the local MCP server](#use-the-local-mcp-server) |
| Use a piece of Docflow in your own project | [Standalone Python recipes](#reuse-components) |

![Docflow moves incoming files into a local library. An assistant can save, search and read via five local MCP tools. A daily job imports Snipd clips from Obsidian. A weekly job selects 50 posts on X and verifies the Likes.](docs/images/docflow-architecture.webp)

## From a saved link to a finished article

1. **Capture.** Add a URL to `Incoming/links.txt` or drop Markdown files,
   PDFs and images into `Incoming/`. The import job archives the files and
   rebuilds the library indexes. Failed URLs stay queued for another attempt.
2. **Find.** Explore new arrivals in **Browse**, or search titles and
   summaries from **Home**. Open a preview to decide what to read next.
3. **Read.** Move an article to **Reading**, highlight passages and return
   to your last position. Mark it **Done** when you finish. **History** lets
   you retrace what you opened, even if you never added it to Reading.

## Run Docflow on macOS

Use Python 3.10 or later. Clone the repository, or unzip the download and
open its folder in Terminal.

```bash
git clone https://github.com/domingogallardo/docflow.git
cd docflow
```

### Import your first document

This example creates a temporary library and imports a Markdown note.
It works without an API key. Run it in a fresh shell on a new installation.
If you already use Docflow, the import wrapper loads your existing
`~/.docflow_env` and can override the example paths. Use the
[existing library instructions](docs/imports.md) instead.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
export DOCFLOW_BASE_DIR="$(mktemp -d)"
export PYTHON_BIN="$PWD/.venv/bin/python"
mkdir -p "$DOCFLOW_BASE_DIR/Incoming"
echo '# Hello Docflow' > "$DOCFLOW_BASE_DIR/Incoming/Hello.md"
bash bin/docflow.sh md
python utils/docflow_server.py --base-dir "$DOCFLOW_BASE_DIR" --port 8080
```

Open [localhost:8080](http://localhost:8080), choose **Browse → Posts**
and open **Hello**. Press Ctrl+C to stop the server. For a permanent library,
[configure a persistent folder and choose your import sources](docs/imports.md).

## Use the local MCP server

Connect an assistant to your library through the Model Context Protocol
(MCP). The client launches [Docflow’s Python server](docflow_mcp.py) on your
Mac and communicates over standard input and output (`stdio`).

| Ask your assistant | Tool |
| --- | --- |
| “Save this article and add it to Reading.” | `guardar_articulo` with `leyendo=true` |
| “Archive this PDF as Urban mobility.” | `guardar_pdf` |
| “Has the file I sent from ChatGPT finished importing?” | `consultar_importacion` |
| “Find articles, podcasts and PDFs about public transport.” | `buscar_articulos` with `tipo="todos"` |
| “Read the first article you found and summarize its argument.” | `leer_articulo` |

### Connect a client

First [configure the library](docs/imports.md#configure-the-library).
Set `PYTHON_BIN` in `~/.docflow_env` to the absolute path of the **main**
Docflow interpreter. Search and reading also require
`DOCFLOW_TAILSCALE_BASE_URL` set to your library’s private HTTPS origin.
For private ChatGPT files, set up the [import receiver](docs/library-import.md).

Install the MCP server in its own environment from the repository root.

```bash
python3 -m venv .venv-mcp
.venv-mcp/bin/python -m pip install -r requirements-mcp.txt
```

For clients that use `mcpServers`, merge this entry into the client configuration.
Replace both occurrences of `/path/to/docflow` with the absolute checkout path.

```json
{
  "mcpServers": {
    "docflow": {
      "command": "/path/to/docflow/.venv-mcp/bin/python",
      "args": ["/path/to/docflow/docflow_mcp.py"]
    }
  }
}
```

Reconnect the client and check that all five tools appear. Try searching for
a title you know before saving a new document. The two save tools write to
your library. [Tool arguments, search filters and import status](docs/imports.md#direct-imports-and-mcp-tools)

## Reuse components

For example, you can turn the HTML body of an email into Markdown with
[one Python file](utils/clipboard_cleaner.py) and two dependencies. From the repository root, try the following import.

```python
from utils.clipboard_cleaner import html_to_compact_markdown

print(html_to_compact_markdown("<p>Read <strong>chapter 3</strong>.</p>"))
# Read **chapter 3**.
```

The [component guide](docs/reuse.md) includes runnable examples and lists
the files to copy for each task.

| Task | Dependencies |
| --- | --- |
| [Convert HTML to Markdown](docs/reuse.md#convert-html-to-markdown) | Beautiful Soup and markdownify |
| [Extract a note title and source URL](docs/reuse.md#index-markdown-notes) | Python standard library |
| [Resume reading across sessions](docs/reuse.md#remember-the-last-reading-position) | Python standard library |

## Optional automations

The diagram shows the author's schedule in Madrid time. Each job needs its
own configuration on the Mac.

### Weekly X review

On Mondays at 03:00, Docflow reviews the previous week's posts from 50
accounts. Python takes a weighted sample and removes duplicates and low-content
posts. GPT-6.1 Terra shortlists up to 200 candidates. GPT-6.2 Sol ranks 50
and writes a short Spanish summary for each.

**The weekly job places Likes on X.** Playwright checks each Like in the
signed-in account. The regular import later downloads the posts and builds
a weekly reading list in ranked order. If recent Likes omit selected posts,
the same import retries their saved URLs before finishing.
Both `tweets` and `tweets --retry-only` also archive queued weekly links in Posts
with 🐦 in the title. Unrelated links stay queued for the normal URL import.

[Configure the account list, customize the prompts and review the commands](docs/x-review.md)

### Daily podcast sync

Save a clip in Snipd and the official Obsidian plugin adds it to the episode
note. At 23:45, Docflow imports updated episodes into **Browse → Podcasts**.
Save another clip tomorrow and the same episode moves back to the top with
all your clips together.

[Set up Snipd and preview the next import](docs/podcasts.md)

## Data and privacy

The library stores documents under `DOCFLOW_BASE_DIR`, generated pages in
`_site/` and reading state in `state/`. Keep the library, API keys and browser
session outside the repository. The reader is intended for private access.

AI features send content to the OpenAI API. For example, the weekly review
sends post text and author handles. Article summaries and image naming also
use the API when configured.

## Guides

| Task | Guide |
| --- | --- |
| Install dependencies, import files or use MCP tools | [Setup and imports](docs/imports.md) |
| Save links from an iPhone | [iPhone capture](docs/iphone-captures.md) |
| Archive a PDF or Markdown file from ChatGPT | [ChatGPT library imports](docs/library-import.md) |
| Understand reading state, metadata and folder dates | [Reading and library storage](docs/library.md) |
| Run the server, rebuild indexes or access the API | [Intranet server and API](docs/intranet.md) |

## Development

After installing the [Python dependencies](docs/imports.md#requirements),
run the test suite from the repository root.

```bash
source ~/.docflow_env
python -m pip install pytest
python -m pytest -q
```

## License

Docflow is available under the [MIT License](LICENSE). You can use, modify
and redistribute the entire project or individual components, including in
commercial projects. Include the copyright and license notice with copies
or substantial portions of the software.

The bundled Inter font is licensed separately under the
[SIL Open Font License 1.1](utils/static/article-reading/inter-4.1/LICENSE.txt).
