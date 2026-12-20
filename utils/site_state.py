"""Persistent local state for done and reading entries."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from utils.site_paths import done_state_path, normalize_rel_path, reading_state_path, state_root
from utils.time_utils import local_now_iso

STATE_VERSION = 1


def _utc_now_iso() -> str:
    return local_now_iso(timespec="seconds")


def _empty_state() -> dict[str, Any]:
    return {"version": STATE_VERSION, "items": {}}


def _read_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return _empty_state()

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return _empty_state()

    if not isinstance(payload, dict):
        return _empty_state()

    items = payload.get("items", {})
    if not isinstance(items, dict):
        items = {}

    cleaned: dict[str, Any] = {}
    for key, value in items.items():
        if not isinstance(key, str):
            continue
        try:
            normalized = normalize_rel_path(key)
        except Exception:
            continue
        cleaned[normalized] = value if isinstance(value, dict) else {}

    return {"version": STATE_VERSION, "items": cleaned}


def _write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)


def load_last_page(base_dir: Path) -> tuple[str, int] | None:
    try:
        payload = json.loads((state_root(base_dir) / "last_page.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(payload, dict):
        path, visited_at = payload.get("path"), payload.get("visited_at")
        if isinstance(path, str) and type(visited_at) is int:
            return path, visited_at
    return None


def save_last_page(base_dir: Path, path: str, visited_at: int) -> None:
    _write_state(state_root(base_dir) / "last_page.json", {"path": path, "visited_at": visited_at})


def load_done_state(base_dir: Path) -> dict[str, Any]:
    return _read_state(done_state_path(base_dir))


def save_done_state(base_dir: Path, state: dict[str, Any]) -> None:
    _write_state(done_state_path(base_dir), state)


def list_done(base_dir: Path) -> set[str]:
    state = load_done_state(base_dir)
    return set(state.get("items", {}).keys())


def load_reading_state(base_dir: Path) -> dict[str, Any]:
    return _read_state(reading_state_path(base_dir))


def save_reading_state(base_dir: Path, state: dict[str, Any]) -> None:
    _write_state(reading_state_path(base_dir), state)


def list_reading(base_dir: Path) -> set[str]:
    state = load_reading_state(base_dir)
    return set(state.get("items", {}).keys())


def set_done_path(
    base_dir: Path,
    rel_path: str,
    *,
    reading_started_at: str | None = None,
) -> bool:
    key = normalize_rel_path(rel_path)
    state = load_done_state(base_dir)
    items: dict[str, dict[str, Any]] = state["items"]
    already = key in items
    entry = items.get(key)
    changed = False

    if not isinstance(entry, dict):
        entry = {}
        items[key] = entry
        changed = True

    if not already or "done_at" not in entry:
        entry["done_at"] = _utc_now_iso()
        changed = True

    if isinstance(reading_started_at, str) and reading_started_at and "reading_started_at" not in entry:
        entry["reading_started_at"] = reading_started_at
        changed = True

    if changed:
        save_done_state(base_dir, state)

    return not already


def clear_done_path(base_dir: Path, rel_path: str) -> bool:
    key = normalize_rel_path(rel_path)
    state = load_done_state(base_dir)
    items: dict[str, dict[str, Any]] = state["items"]
    if key not in items:
        return False
    items.pop(key, None)
    save_done_state(base_dir, state)
    return True


def is_done(base_dir: Path, rel_path: str) -> bool:
    key = normalize_rel_path(rel_path)
    return key in list_done(base_dir)


def set_reading_path(base_dir: Path, rel_path: str) -> bool:
    key = normalize_rel_path(rel_path)
    state = load_reading_state(base_dir)
    items: dict[str, dict[str, Any]] = state["items"]
    already = key in items
    if not already:
        items[key] = {"reading_at": _utc_now_iso()}
        save_reading_state(base_dir, state)
    return not already


def move_to_reading(base_dir: Path, rel_path: str) -> bool:
    """Move a library file to Reading, including a previously completed file."""
    changed = set_reading_path(base_dir, rel_path)
    return clear_done_path(base_dir, rel_path) or changed


def pop_reading_path(base_dir: Path, rel_path: str) -> dict[str, Any] | None:
    key = normalize_rel_path(rel_path)
    state = load_reading_state(base_dir)
    items: dict[str, dict[str, Any]] = state["items"]
    value = items.pop(key, None)
    if value is not None:
        save_reading_state(base_dir, state)
    return value


def is_reading(base_dir: Path, rel_path: str) -> bool:
    key = normalize_rel_path(rel_path)
    return key in list_reading(base_dir)
