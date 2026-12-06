"""Private stdio MCP server for archiving web articles in Docflow."""

import asyncio
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
RESULT_PREFIX = "DOCFLOW_ARTICLE_RESULT "


def run_archive(url: str) -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("CONTROL_PLANE_API_KEY", None)
    completed = subprocess.run(
        ["/bin/bash", str(ROOT / "bin/docflow.sh"), "--article-url", "--", url],
        cwd=ROOT, env=environment, capture_output=True, text=True, errors="replace",
    )
    if completed.returncode == 75:
        return {"status": "busy", "message": "Docflow is running. Please retry shortly."}
    for line in reversed(completed.stdout.splitlines()):
        if line.startswith(RESULT_PREFIX):
            result = json.loads(line.removeprefix(RESULT_PREFIX))
            if completed.returncode:
                result["message"] = "The article is archived, but an intranet index failed to rebuild."
            return result
    error_prefix = "Article archival failed: "
    for line in completed.stderr.splitlines():
        if line.startswith(error_prefix):
            # The worker may log URLs or dependencies with local filesystem paths.
            if line.endswith("Invalid characters in article URL") or line.endswith("without embedded credentials"):
                return {"status": "failed", "message": "Provide one valid HTTP(S) article URL."}
            break
    return {"status": "failed", "message": "Docflow could not confirm the archived Markdown and HTML."}


def create_server():
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    server = FastMCP("Docflow", instructions=(
        "Archive a web article in Domingo's Docflow when asked to save its URL. "
        "Pass the exact URL provided or verified. Report the returned status, including any index warning."
    ))

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True,
    ))
    async def guardar_articulo(url: str) -> dict[str, str]:
        """Download one article from an HTTP(S) URL and archive it in Docflow now."""
        return await asyncio.to_thread(run_archive, url)

    return server


if __name__ == "__main__":
    os.environ.pop("CONTROL_PLANE_API_KEY", None)
    create_server().run(transport="stdio")
