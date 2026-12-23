"""Consistent SQLite online backup and verified, non-overwriting offline restore."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def verify(path: Path) -> dict:
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        result = db.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise ValueError("SQLite integrity verification failed")
        return {
            "integrity": result,
            "incidents": db.execute("SELECT count(*) FROM incidents").fetchone()[0],
            "events": db.execute("SELECT count(*) FROM events").fetchone()[0],
        }


def copy_database(source: Path, destination: Path) -> dict:
    if destination.exists():
        raise FileExistsError("Destination exists; restore to a new path with the service stopped")
    verify(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as src:
            with sqlite3.connect(destination) as target:
                src.backup(target)
        return verify(destination)
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "restore", "verify"])
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, nargs="?")
    args = parser.parse_args()
    if args.operation == "verify":
        result = verify(args.source)
    elif args.destination is None:
        parser.error("destination required")
    else:
        result = copy_database(args.source, args.destination)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
