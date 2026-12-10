#!/usr/bin/env python3
"""Compare two exports of a record, path by path, and say which differences the revisions explain.

    compare.py REFERENCE REBUILT [--revised] [--show N]

REFERENCE and REBUILT are files written by `record.py HOME OUT` (with OUT.storage.json beside
each). The comparison covers the set of registered paths and, for each path, its description,
its tags, its attributes and what the listing measured (files and bytes), then the storage's
settings. Times, IDs and the slug are not in an export, so they are not compared.

With --revised, the reference is first passed through revise.py and given the display settings
of data/record-settings.json, which is what a rebuild is meant to produce. Each difference from the plain
reference is then either explained (the rebuild has exactly the revised value) or unexplained.
Exit status: 0 no unexplained difference, 1 some, 2 bad input.
"""
from __future__ import annotations

import argparse
import collections
import copy
import json
import sys

import record as rec
import revise

FIELDS = ("description", "tags", "attributes", "measured")
STORAGE_IGNORED = {"slug"}


def by_path(items: list[dict]) -> dict[str, dict]:
    return {item["path"]: item for item in items}


def expected_root(root: dict, config: dict) -> None:
    """Give the reference's root the display settings a rebuild writes, in place."""
    if config.get("root_description"):
        root["description"] = config["root_description"]
    attributes = {key: value for key, value in root.get("attributes", {}).items() if not key.startswith("ui.")}
    attributes.update(config.get("root_attributes") or {})
    attributes.update(rec.display_attributes(config))
    root["attributes"] = attributes


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare two record exports.")
    parser.add_argument("reference")
    parser.add_argument("rebuilt")
    parser.add_argument("--revised", action="store_true", help="explain differences by revise.py and the display settings")
    parser.add_argument("--listing", help="the inventory's Parquet glob, for the revision that needs it")
    parser.add_argument("--show", type=int, default=3, help="unexplained examples to print per category")
    parser.add_argument("--settings", default=rec.SETTINGS)
    args = parser.parse_args()
    try:
        reference, rebuilt = rec.read_items(args.reference), rec.read_items(args.rebuilt)
        storages = [json.load(open(path + ".storage.json")) for path in (args.reference, args.rebuilt)]
        config = json.load(open(args.settings))
    except (OSError, ValueError) as problem:
        print(f"compare: error: {problem}", file=sys.stderr)
        return 2

    old, new = by_path(reference), by_path(rebuilt)
    for side in (old, new):  # a view's answer is a figure of its build, checked by check.py, not a setting
        if "" in side:
            side[""]["attributes"] = rec.without_answers(side[""].get("attributes") or {})
    wanted, rules = old, {}
    if args.revised:
        revised = copy.deepcopy(reference)
        rules = revise.revise(revised, args.listing)
        wanted = by_path(revised)
        if "" in wanted:
            expected_root(wanted[""], config)

    print(f"paths: {len(old):,} in the reference, {len(new):,} in the rebuild, "
          f"{len(old.keys() - new.keys()):,} only in the reference, {len(new.keys() - old.keys()):,} only in the rebuild")
    unexplained = len(old.keys() ^ new.keys())
    for path in sorted(old.keys() ^ new.keys())[:args.show]:
        print(f"    only in {'the reference' if path in old else 'the rebuild'}: {path!r}")

    print(f"{'field':<12} {'identical':>10} {'differ':>8} {'explained':>10} {'unexplained':>12}")
    key_counts: collections.Counter[str] = collections.Counter()
    for field in FIELDS:
        same = explained = odd = 0
        examples = []
        for path in old.keys() & new.keys():
            before, after, target = old[path].get(field), new[path].get(field), wanted[path].get(field)
            if before == after == target:
                same += 1
            elif after == target:
                explained += 1
            else:
                odd += 1
                examples.append(path)
            if before != after and isinstance(before or {}, dict) and field != "measured":
                for key in (before or {}).keys() | (after or {}).keys():
                    if (before or {}).get(key) != (after or {}).get(key):
                        key_counts[f"{field[:-1]} {key if not key.startswith('ui.view.') else 'ui.view.*'}"] += 1
        unexplained += odd
        print(f"{field:<12} {same:>10,} {explained + odd:>8,} {explained:>10,} {odd:>12,}")
        for path in sorted(examples)[:args.show]:
            print(f"    unexplained: {path!r}")

    if key_counts:
        print("keys that differ (paths):")
        for key, count in sorted(key_counts.items(), key=lambda pair: (-pair[1], pair[0])):
            print(f"    {count:>6,}  {key}")
    if rules:
        print("revisions applied to the reference (paths changed by each rule):")
        for rule, count in rules.items():
            print(f"    {count:>6,}  {rule}")

    print("storage settings:")
    target = dict(storages[0])
    if args.revised:
        target["live_listing"] = config["storage"].get("live_listing", True)
    for key in sorted(storages[0].keys() | storages[1].keys()):
        before, after = storages[0].get(key), storages[1].get(key)
        if before == after:
            continue
        ok = key in STORAGE_IGNORED or after == target.get(key)
        unexplained += 0 if ok else 1
        print(f"    {key}: {json.dumps(before)} -> {json.dumps(after)}  ({'expected' if ok else 'UNEXPLAINED'})")
    print(f"compare: {unexplained} unexplained differences", file=sys.stderr)
    return 1 if unexplained else 0


if __name__ == "__main__":
    sys.exit(main())
