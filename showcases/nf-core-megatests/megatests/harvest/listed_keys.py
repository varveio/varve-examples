"""Say what the listing being built names under each cached key, and stop if the cache holds another object.

Usage: python3 listed_keys.py META_DB OUT_TXT RAW_DIR [RAW_DIR...] [--changed FILE]
Needs: inv (metadata_files.py). Writes key<TAB>size<TAB>etag<TAB>changed|same, one cached key of
this listing per line. The readers of the cache (raw_files.iter_raw, file_headers.py,
report_errors.py) read a cached object only if it is the one this file names: the same size and
ETag. --changed FILE is the keys a diff of two listings marks changed (listing_diff.py
--changed-keys); a cached row without an ETag, as an earlier fetcher wrote it, is not trusted for
those.

Exits 5 when a cached object is not the one the listing names. Its bytes are of another object, a
report replaced by a later run's for one, and a build must not describe the new object from them:
fetch again for this listing, or build with the listing the cache was fetched for.
"""
import argparse
import os
import sys

import duckdb

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import raw_files  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("database")
parser.add_argument("out")
parser.add_argument("raw", nargs="+")
parser.add_argument("--changed")
args = parser.parse_args()

changed = set()
if args.changed:
    with open(args.changed) as handle:
        changed = {line.rstrip("\n") for line in handle}
con = duckdb.connect(args.database, read_only=True)
cached = set()
for raw in args.raw:
    index = os.path.join(raw, "index.tsv")
    if os.path.exists(index):
        for line in open(index):
            parts = line.split("\t")
            if len(parts) > 1:
                cached.add(parts[1])
con.execute("create temp table cached(key varchar)")
con.executemany("insert into cached values (?)", [(key,) for key in sorted(cached)])
rows = con.execute("select i.key, i.size, coalesce(i.etag, '') from inv i semi join cached c on i.key = c.key order by 1").fetchall()
listed = {key: (str(size), etag.strip('"'), key in changed) for key, size, etag in rows}
with open(args.out, "w") as out:
    out.write("".join(f"{key}\t{size}\t{etag}\t{'changed' if is_changed else 'same'}\n" for key, (size, etag, is_changed) in listed.items()))
print(f"listed_keys: {len(listed)} of {len(cached)} cached objects are in this listing", file=sys.stderr)

stale = []
for raw in args.raw:
    if os.path.exists(os.path.join(raw, "index.tsv")):
        stale += raw_files.cache_rows(raw, listed)[1]
if stale:
    print(f"listed_keys: {len(stale)} cached object{'s are' if len(stale) > 1 else ' is'} not the one this listing names (another size or ETag); "
          "no parser reads them. Fetch them for this listing, or build with the listing the cache was fetched for:", file=sys.stderr)
    for row in sorted(stale, key=lambda row: row[1])[:20]:
        print(f"  {row[1]}", file=sys.stderr)
    sys.exit(5)
