# SPDX-License-Identifier: GPL-3.0-or-later
"""Saved programs. Each is a JSON file in the app's data directory."""

import json
import os
from pathlib import Path

from gi.repository import GLib


def get_directory() -> Path:
    return Path(GLib.get_user_data_dir()) / "robuddy" / "programs"


def clean_name(name: str) -> str:
    """Make a name that is also a valid file name."""
    name = "".join(c for c in name if c.isprintable() and c not in '/\\').strip().lstrip(".").strip()
    while len(name.encode()) > 200:
        name = name[:-1]
    return name


def _path(name: str) -> Path:
    return get_directory() / f"{name}.json"


def list_names() -> list[str]:
    return sorted((path.stem for path in get_directory().glob("*.json")), key=str.casefold)


def unique_name(name: str) -> str:
    names = {existing.casefold() for existing in list_names()}
    candidate, i = name, 2
    while candidate.casefold() in names:
        candidate, i = f"{name} {i}", i + 1
    return candidate


def load(name: str) -> dict:
    """Read a program. An unreadable file gives an empty one."""
    try:
        state = json.loads(_path(name).read_text("utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def save(name: str, state: dict) -> None:
    get_directory().mkdir(parents=True, exist_ok=True)
    temporary = get_directory() / ".saving"
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    os.replace(temporary, _path(name))


def rename(old: str, new: str) -> None:
    os.rename(_path(old), _path(new))


def delete(name: str) -> None:
    _path(name).unlink(missing_ok=True)
