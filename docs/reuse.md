# Reuse Docflow components

[Docflow](../README.md) · [Install the full library](../README.md#run-docflow-on-macos)

Pick a recipe and run its commands from the repository root. The first two
examples each need just one source file. The third uses a small package.
In a separate project, copy only the listed files and keep the import paths
shown below. None of these examples reads your Docflow configuration or
calls an AI service.

## Convert HTML to Markdown

**File** · [clipboard_cleaner.py](../utils/clipboard_cleaner.py)

This is useful for archiving an HTML email. The converter removes layout
tables and invisible characters. It unwraps table cells, so use another
converter for a spreadsheet whose row and column structure matters.

```bash
python3 -m pip install beautifulsoup4 markdownify
PYTHONPATH=utils python3 - <<'PY'
from clipboard_cleaner import html_to_compact_markdown

email = "<table><tr><td><p>Read <strong>chapter 3</strong>.</p></td></tr></table>"
print(html_to_compact_markdown(email))
PY
```

The result is `Read **chapter 3**.` On a Mac, run
`python3 utils/clipboard_cleaner.py --help` for the clipboard interface.

## Index Markdown notes

**File** · [markdown_utils.py](../utils/markdown_utils.py)

These functions use the Python standard library. Pass in a string from a
note or file and use the returned values in your own search index.

```bash
PYTHONPATH=utils python3 - <<'PY'
from markdown_utils import extract_markdown_title, first_markdown_http_url

note = """# Field notes

Read the [source](https://example.org/report).
"""
print(extract_markdown_title(note))
print(first_markdown_http_url(note))
PY
```

Expected output:

```text
Field notes
https://example.org/report
```

## Remember the last reading position

**Files** · [reading_position_store.py](../utils/reading_position_store.py),
[site_paths.py](../utils/site_paths.py) and [time_utils.py](../utils/time_utils.py)

In your own project, place those three files under `utils/` with an empty
`utils/__init__.py`. They use the standard library. Run this example from
the project root. Replace the temporary folder with a persistent directory
to keep positions across sessions.

```bash
python3 - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from utils.reading_position_store import (
    load_reading_position_for_path,
    save_reading_position_for_path,
)

with TemporaryDirectory() as folder:
    root = Path(folder)
    document = "notes/chapter-3.html"
    save_reading_position_for_path(root, document, {"progress": 0.42})
    saved = load_reading_position_for_path(root, document)
    print(f"Resume at {saved['progress']:.0%}")
PY
```

The example prints `Resume at 42%`. The document key is a relative path.
The store keeps reading history separately from the current scroll position.

## Adapt a larger workflow

The [weekly X review](x-review.md) combines Chromium, the OpenAI API and
private local state. For a read-only starting point, run the `plan` command
after configuring a corpus. The [Snipd import](podcasts.md) also has a
preview command. Both workflows use project modules, so keep the repository
layout when working with them.
