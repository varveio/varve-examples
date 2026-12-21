#!/usr/bin/env python3
"""Pack a checked record into the archive a read-only Varve server starts from.

    pack.py HOME OUT_DIR --name NAME [--date YYYY-MM-DD] [--inputs MANIFEST] [--revisions REPORT]

Writes OUT_DIR/NAME.tar.gz, holding db/varve.db and inventories/ at its root and nothing else of
the home, and OUT_DIR/NAME.manifest.json with its size, its SHA-256, the Varve version that
wrote the record, the checksum of the inputs manifest, the build date and the record's counts.

The archive is the same, byte for byte, for the same home: entries are sorted, owners and
permissions are fixed, and every time stamp is the inventory's listing time. The build date is
recorded in the manifest only. Nothing is uploaded.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sqlite3
import sys
import tarfile

import record as rec

#: What the hosting side accepts (its runbook and start script).
MAX_ARCHIVE_BYTES = 1610612736  # 1.5 GiB compressed
MAX_TOTAL_BYTES = 3 * (1 << 30)  # the archive and its unpacked files together
NAME = re.compile(r"^[A-Za-z0-9._-]+$")
#: The record schema each Varve release line writes. A server refuses a record at another schema, and a
#: record is upgraded in place by the first command of a later release, so a pack must be made with the
#: release the server runs.
SCHEMA_VERSIONS = {"0.3": 2, "0.4": 6}


def schema_version(varve_version: str) -> int | None:
    """The record schema of a Varve release, from its version (v0.4.0-rc.1 is 0.4); None for a release not
    listed and for a development build (0.1.0-dev, v0.3.0-42-gfa5263d), whose schema may be ahead of its tag."""
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.\d+(?:-rc\.\d+)?(?:\+dirty)?", varve_version)
    return SCHEMA_VERSIONS.get(f"{found.group(1)}.{found.group(2)}") if found else None


def validate_home(home: str, names: list[str], schema: int, need_inventory: bool = True) -> list[str]:
    """Every reason this home must not be packed: the rules of the server that will start from it."""
    problems = []
    if need_inventory and not any(name.startswith("inventories/") for name in names):
        problems.append("no file under inventories/: the server would have no listing to answer from")
    for name in names:
        path = os.path.join(home, name)
        parents = [os.path.join(home, *name.split("/")[:depth]) for depth in range(1, name.count("/") + 1)]
        if any(os.path.islink(parent) for parent in parents):
            problems.append(f"{name}: a folder above it is a link")
        if os.path.islink(path) or not os.path.isfile(path) or os.stat(path).st_nlink > 1:
            problems.append(f"{name}: not a plain file (a link or a special file)")
        if not all(NAME.match(part) for part in name.split("/")):
            problems.append(f"{name}: a name with a character outside letters, digits, '.', '_' and '-'")
    connection = sqlite3.connect(f"file:{os.path.join(home, 'db', 'varve.db')}?mode=ro", uri=True)
    try:
        version = connection.execute("select max(version_id) from goose_db_version where is_applied = 1").fetchone()[0]
        if version != schema:
            problems.append(f"the record is at schema version {version}, not {schema}: another Varve build opened this home")
        tables = [row[0] for row in connection.execute("select name from sqlite_master where type = 'table'")]
        newer = [f"{table}.{row[1]}" for table in tables for row in connection.execute(f'pragma table_info("{table}")') if row[1].startswith("own_")]
        if newer and schema < 3:  # stored figures (own_ columns) came with schema 3
            problems.append(f"columns of a newer schema are present: {', '.join(newer[:3])}")
    finally:
        connection.close()
    return problems



def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def members(home: str) -> list[str]:
    """The files to pack, relative to the home, sorted."""
    database = os.path.join(home, "db", "varve.db")
    if not os.path.isfile(database):
        raise FileNotFoundError(f"{database}: not a Varve home")
    for suffix in ("-wal", "-journal"):
        if os.path.exists(database + suffix) and os.path.getsize(database + suffix):
            raise RuntimeError(f"{database}{suffix} is not empty: a varve command is still running, or one stopped midway")
    out = ["db/varve.db"]
    for current, names, files in os.walk(os.path.join(home, "inventories")):
        names.sort()
        out += [os.path.relpath(os.path.join(current, name), home) for name in sorted(files)]
    return sorted(out)


def write_archive(home: str, archive: str, names: list[str], mtime: int) -> None:
    with open(archive, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=6) as zipped, \
            tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
        folders: set[str] = set()
        for name in names:
            parts = name.split("/")[:-1]
            for depth in range(1, len(parts) + 1):
                folder = "/".join(parts[:depth])
                if folder not in folders:
                    folders.add(folder)
                    info = tarfile.TarInfo(folder)
                    info.type, info.mode, info.mtime = tarfile.DIRTYPE, 0o755, mtime
                    tar.addfile(info)
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = os.path.getsize(os.path.join(home, name)), 0o644, mtime
            with open(os.path.join(home, name), "rb") as handle:
                tar.addfile(info, handle)


def main() -> int:
    parser = argparse.ArgumentParser(description="Pack a Varve home for a read-only server.")
    parser.add_argument("home")
    parser.add_argument("out_dir")
    parser.add_argument("--name", required=True, help="archive name without extension, such as nf-core-2026-12-09")
    parser.add_argument("--date", default=None, help="build date for the manifest (default: today, UTC)")
    parser.add_argument("--inputs", help="the inputs manifest, whose SHA-256 the pack manifest records")
    parser.add_argument("--revisions", help="revise.py's report, copied into the manifest")
    parser.add_argument("--settings", default=rec.SETTINGS)
    args = parser.parse_args()

    if not NAME.match(args.name) or args.name in (".", ".."):
        print("pack: error: --name is a file name: letters, digits, '.', '_' and '-'", file=sys.stderr)
        return 2
    with open(args.settings) as handle:
        config = json.load(handle)
    record = rec.Record(args.home)
    slug = config["storage"]["slug"]
    try:
        storage = record.storage(slug)
        listing_on = [other["slug"] for other in record.storages() if other.get("live_listing")]
        if storage is None or listing_on:
            raise rec.VarveError(f"storage {slug} is missing, or live listing on for {listing_on}: run check.py first")
        root = record.json("show", f"{slug}:")
        total = record.json("find", f"{slug}:", "-L", "1")["total"]
        varve = record.version()
        schema = schema_version(varve["version"])
        if schema is None:
            raise RuntimeError(f"varve {varve['version']} is not a release this showcase knows: add its record schema to SCHEMA_VERSIONS")
        names = members(record.home)
        problems = validate_home(record.home, names, schema, config["storage"].get("inventory", True))
        if problems:
            raise RuntimeError("the home breaks the hosting rules:\n  " + "\n  ".join(problems))
    except (rec.VarveError, OSError, RuntimeError) as problem:
        print(f"pack: error: {problem}", file=sys.stderr)
        return 2

    listed = (storage.get("inventory_use") or {}).get("published_at")
    mtime = int(dt.datetime.fromisoformat(listed[:19] + "+00:00").timestamp()) if listed else 0
    os.makedirs(args.out_dir, exist_ok=True)
    archive = os.path.join(args.out_dir, args.name + ".tar.gz")
    write_archive(record.home, archive, names, mtime)

    unpacked = sum(os.path.getsize(os.path.join(record.home, name)) for name in names)
    packed = os.path.getsize(archive)
    if packed > MAX_ARCHIVE_BYTES or packed + unpacked > MAX_TOTAL_BYTES:
        os.remove(archive)
        print(f"pack: error: {packed:,} bytes packed and {unpacked:,} unpacked is over the hosting limits; no archive is left", file=sys.stderr)
        return 2
    subtree = ((root.get("observation") or {}).get("subtree")) or {}
    manifest = {
        "archive": os.path.basename(archive),
        "bytes": packed,
        "unpacked_bytes": unpacked,
        "object_name": f"packs/nf-core/{args.name.removeprefix('nf-core-')}.tar.gz",
        "schema_version": schema,
        "sha256": sha256(archive),
        "build_date": args.date or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
        "varve": varve,
        "storage": {"slug": slug, "uri": storage.get("uri"), "live_listing": storage.get("live_listing"), "anonymous": storage.get("anonymous")},
        "storages_with_live_listing": listing_on,
        "inventory": {"listed_at": listed, "manifest_digest": (storage.get("inventory_use") or {}).get("manifest_digest")},
        "counts": {"registered_paths": total - 1, "files": subtree.get("file_count"), "bytes": subtree.get("size_bytes"), "archive_files": len(names)},
        "inputs_manifest_sha256": sha256(args.inputs) if args.inputs else None,
        "revisions": json.load(open(args.revisions)) if args.revisions else None,
    }
    with open(os.path.join(args.out_dir, args.name + ".manifest.json"), "w") as handle:
        json.dump(manifest, handle, indent=1, sort_keys=True)
        handle.write("\n")
    print(f"pack: {archive}")
    print(f"pack: {manifest['bytes']:,} bytes ({unpacked:,} unpacked), sha256 {manifest['sha256']}")
    print(f"pack: {manifest['counts']['registered_paths']:,} registered paths, {manifest['counts']['files'] or 0:,} files listed, varve {manifest['varve']['version']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
