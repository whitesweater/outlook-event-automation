#!/usr/bin/env python3
"""Create a deterministic, secret-free manifest for deployed project files."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path


INCLUDED_FILES = (
    ".env.example",
    "README.md",
    "config.example.json",
    "event_agent.py",
)
INCLUDED_TREES = ("deploy", "docs", "fixtures", "integrations", "scripts")
EXCLUDED_NAMES = {".env", "config.local.json", "last_run.json", "notification_state.json"}
EXCLUDED_SUFFIXES = {".db", ".log", ".sqlite", ".sqlite3", ".pyc"}


def safe(path: Path) -> bool:
    return (
        path.name not in EXCLUDED_NAMES
        and path.suffix.lower() not in EXCLUDED_SUFFIXES
        and "token" not in path.name.lower()
        and "__pycache__" not in path.parts
        and "data" not in path.parts
    )


def files(root: Path) -> list[Path]:
    selected = [root / relative for relative in INCLUDED_FILES if (root / relative).is_file()]
    for tree in INCLUDED_TREES:
        tree_path = root / tree
        if tree_path.is_dir():
            selected.extend(path for path in tree_path.rglob("*") if path.is_file() and safe(path.relative_to(root)))
    return sorted(set(selected), key=lambda path: path.relative_to(root).as_posix())


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="Service source root or deployed application directory")
    args = parser.parse_args()
    root = args.root.resolve()
    if not (root / "event_agent.py").is_file():
        parser.error(f"not a service root (event_agent.py missing): {root}")
    for path in files(root):
        print(f"{digest(path)}  {path.relative_to(root).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
