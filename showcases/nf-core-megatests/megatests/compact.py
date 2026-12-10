#!/usr/bin/env python3
"""Rewrite a Varve home's database file without the space that deleted rows left behind.

    compact.py HOME

SQLite keeps the pages of deleted rows in the file until it is rebuilt, so a record whose paths
were unregistered and loaded again still holds the old text, unreferenced. A pack must not
carry it: this runs SQLite's VACUUM, which copies the live rows into a new file. It changes no
row. It is the one place the showcase opens Varve's database directly, because the CLI has no
command for it; run it only while no varve command is using the home.
"""
from __future__ import annotations

import os
import sqlite3
import sys


def compact(home: str) -> tuple[int, int]:
    """Vacuum HOME/db/varve.db. Returns its size in bytes before and after."""
    path = os.path.join(home, "db", "varve.db")
    before = os.path.getsize(path)
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        connection.execute("VACUUM")
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        connection.close()
    return before, os.path.getsize(path)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        sys.exit(2)
    old, new = compact(sys.argv[1])
    print(f"compact: {old:,} bytes -> {new:,} bytes")
