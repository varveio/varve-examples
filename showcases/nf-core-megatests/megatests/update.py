#!/usr/bin/env python3
"""Merge a new build's items into the items a record was loaded from, touching only what changed in the bucket.

    update.py LOADED_ITEMS NEW_ITEMS DIFF_JSON NEW_PARQUET_GLOB OUT_ITEMS [--as-of DATE] [--report FILE]

LOADED_ITEMS  the items of the last load (the load's --state file)
NEW_ITEMS     the items a build made from the new listing
DIFF_JSON     listing_diff.py's output for the old and the new listing
OUT_ITEMS     the items to revise and load next

For each path, one rule decides, and the report counts the paths under each:

  new        the path is not in the record: take the new item.
  rederived  an object under the path is new or changed: take the new item, so the facts,
             description and tags follow the new files. A parent folder is covered because the
             objects of its subfolders are under it too.
  kept       nothing under the path is new or changed: keep the loaded item as it is. Files that
             were only deleted do not change what a run did, and its report may be among the
             deleted, so a build from what is left would know less than the record does.
  removed    the listing holds no object under the path any more: keep the item with all its
             facts, and mark it with the tag folder.state=removed and the attribute
             removed.as-of. Nothing is unregistered: a record of a folder outlives the folder,
             as Varve itself keeps a registered path whose storage is absent.
  returned   a path marked removed has objects again: take the new item and drop the mark.

The storage root is never taken from a build. Human edits are kept by load.py, which compares
the record with the loaded items before it writes.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys

import listing_folders
import record as rec

REMOVED_TAG = "folder.state"
REMOVED_ATTRIBUTE = "removed.as-of"


def merge(loaded: list[dict], built: list[dict], touched: set[str], present: dict[str, int], as_of: str) -> tuple[list[dict], dict[str, int]]:
    """Apply the rules. `present` maps each loaded path to the number of objects under it in the new listing."""
    new_items = {item["path"]: item for item in built}
    counts: collections.Counter[str] = collections.Counter()
    out = []
    for item in loaded:
        path = item["path"]
        was_removed = (item.get("tags") or {}).get(REMOVED_TAG) == "removed"
        if not path:
            out.append(item)
        elif not present.get(path) and path != "/":
            if not was_removed:
                item = {**item, "tags": {**(item.get("tags") or {}), REMOVED_TAG: "removed"},
                        "attributes": {**(item.get("attributes") or {}), REMOVED_ATTRIBUTE: as_of}}
                counts["removed"] += 1
            else:
                counts["kept"] += 1
            out.append(item)
        elif path in new_items and (was_removed or path in touched):
            counts["returned" if was_removed else "rederived"] += 1
            out.append(new_items[path])
        elif was_removed:  # there again, and no build describes it: keep its facts, drop the mark
            counts["returned"] += 1
            out.append({**item, "tags": {key: value for key, value in item["tags"].items() if key != REMOVED_TAG},
                        "attributes": {key: value for key, value in item["attributes"].items() if key != REMOVED_ATTRIBUTE}})
        else:
            counts["kept"] += 1
            out.append(item)
    known = {item["path"] for item in loaded}
    for path, item in new_items.items():
        if path and path not in known:
            counts["new"] += 1
            out.append(item)
    out.sort(key=lambda item: item["path"])
    return out, {rule: counts.get(rule, 0) for rule in ("new", "rederived", "returned", "kept", "removed")}


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge a new build's items into a record's loaded items.")
    parser.add_argument("loaded")
    parser.add_argument("built")
    parser.add_argument("diff")
    parser.add_argument("listing")
    parser.add_argument("out")
    parser.add_argument("--as-of", required=True, help="the new listing's date, written on paths marked removed")
    parser.add_argument("--rederive", action="append", default=[], metavar="PATH",
                        help="also take this path from the build though nothing under it changed, after a fix to a parser (repeatable)")
    parser.add_argument("--rederive-from", metavar="FILE", help="a file of paths, one per line, to take from the build as --rederive does")
    parser.add_argument("--report")
    args = parser.parse_args()
    loaded, built = rec.read_items(args.loaded), rec.read_items(args.built)
    with open(args.diff) as handle:
        touched = set(json.load(handle)["touched"]) | set(args.rederive)
    if args.rederive_from:
        with open(args.rederive_from) as handle:
            touched |= {line.rstrip("\n") for line in handle if line.strip()}
    present = listing_folders.objects_under(args.listing, {item["path"] for item in loaded if item["path"] and item["path"] != "/"})
    merged, counts = merge(loaded, built, touched, present, args.as_of)
    rec.write_json(args.out, merged)
    for rule, count in counts.items():
        print(f"update: {rule:<10} {count:>7,} paths", file=sys.stderr)
    if args.report:
        with open(args.report, "w") as handle:
            json.dump(counts, handle, indent=1)
            handle.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
