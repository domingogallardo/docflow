"""Shared catalog and saved Browse topics for Posts 2026."""

from __future__ import annotations

import json
from pathlib import Path
import re
import unicodedata

from utils.site_paths import state_root

CATALOG = Path(__file__).resolve().parents[1] / "docs" / "temas-posts-2026.md"
STATE_NAME = "post_topics_2026.json"
BROWSE_THRESHOLD = "0.5"


def catalog_questions(path: Path = CATALOG) -> tuple[list[dict[str, str]], dict[str, str]]:
    questions, labels = [], {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or line.startswith(("| Botón |", "|---")):
            continue
        label, description = (part.strip() for part in line.strip("|").split("|"))
        ascii_label = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode()
        name = re.sub(r"[^a-z0-9]+", "_", ascii_label.lower()).strip("_")
        if not name or not description or name in labels:
            raise ValueError("Invalid or duplicate topic in catalog")
        labels[name] = label
        questions.append({
            "type": "predicate",
            "name": name,
            "instructions": (
                f"Botón «{label}». {description} "
                "¿Una persona que pulse este botón encontraría aquí una lectura sobre ese tema? "
                "Una mención de pasada es insuficiente."
            ),
        })
    if not questions:
        raise ValueError("Topic catalog is empty")
    return questions, labels


def load_browse_topics(base_dir: Path) -> tuple[dict[str, str], dict[str, tuple[str, ...]]]:
    """Return catalog labels and saved topic IDs for the Browse threshold."""
    try:
        state = json.loads((state_root(base_dir) / STATE_NAME).read_text(encoding="utf-8"))
        _, labels = catalog_questions()
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(state, dict) or state.get("version") != 1:
        return {}, {}
    items = state.get("items")
    if not isinstance(items, dict):
        return {}, {}

    by_path = {}
    refusals = state.get("refusals", {})
    for path, item in items.items():
        if path in refusals:
            continue
        levels = item.get("topics") if isinstance(item, dict) else None
        names = levels.get(BROWSE_THRESHOLD) if isinstance(levels, dict) else None
        if isinstance(names, list):
            by_path[path] = tuple(name for name in names if isinstance(name, str) and name in labels)
    return labels, by_path
