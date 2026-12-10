#!/usr/bin/env python3
"""Write a manifest of every input a build read: the listing's parts and each cached file.

    input_manifest.py WORK OUT.tsv [--summary FILE]

OUT.tsv has one line per input, sorted: source, name, bytes, sha256. The sources are
  listing   the inventory's Parquet parts (WORK/listing)
  catalog nf-co.re's pipelines.json and components.json (WORK/ext) and each cached output
            docs page (WORK/catalog/cache)
  bucket    each object fetched from the bucket, by its key, with the bytes kept: a whole small
            file, or the documented range of a larger one (WORK/harvest/raw and raw_head)
Objects that were listed but gone when fetched are counted in the summary and have no line.
The manifest holds names and checksums only, no content, so it can be kept beside a pack.
The summary (JSON) has the counts and bytes per source and the manifest's own SHA-256.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import sys


def sha256(path: str) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
            size += len(block)
    return size, digest.hexdigest()


def rows(work: str):
    counts: collections.Counter[str] = collections.Counter()
    listing = os.path.join(work, "listing")
    for name in sorted(os.listdir(listing)) if os.path.isdir(listing) else []:
        if name.endswith(".parquet"):
            yield ("listing", name, *sha256(os.path.join(listing, name)))
    for folder, source in ((os.path.join(work, "ext"), "catalog"), (os.path.join(work, "catalog", "cache", "docs_output"), "catalog")):
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if not name.endswith(".err"):
                yield (source, name, *sha256(os.path.join(folder, name)))
    for raw in ("raw", "raw_head"):
        index = os.path.join(work, "harvest", raw, "index.tsv")
        if not os.path.exists(index):
            continue
        latest: dict[str, list[str]] = {}
        for line in open(index):
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 4:
                latest[parts[1]] = parts
        for key in sorted(latest):
            status = latest[key][3]
            counts[f"{raw}:{status}"] += 1
            if status == "ok":
                yield ("bucket" if raw == "raw" else "bucket-head", key, *sha256(os.path.join(work, "harvest", raw, latest[key][2])))
    yield ("#counts", json.dumps(counts, sort_keys=True), 0, "")


def main() -> int:
    parser = argparse.ArgumentParser(description="Write the manifest of a build's inputs.")
    parser.add_argument("work")
    parser.add_argument("out")
    parser.add_argument("--summary")
    args = parser.parse_args()
    totals: dict[str, dict[str, int]] = collections.defaultdict(lambda: {"files": 0, "bytes": 0})
    statuses = {}
    with open(args.out, "w") as out:
        for source, name, size, digest in rows(args.work):
            if source == "#counts":
                statuses = json.loads(name)
                continue
            out.write(f"{source}\t{name}\t{size}\t{digest}\n")
            totals[source]["files"] += 1
            totals[source]["bytes"] += size
    summary = {"manifest_sha256": sha256(args.out)[1], "sources": totals, "bucket_objects_by_status": statuses}
    if args.summary:
        with open(args.summary, "w") as handle:
            json.dump(summary, handle, indent=1, sort_keys=True)
            handle.write("\n")
    for source, total in sorted(totals.items()):
        print(f"manifest: {source:<12} {total['files']:>8,} files {total['bytes']:>16,} bytes", file=sys.stderr)
    print(f"manifest: sha256 {summary['manifest_sha256']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
