"""Write the keys of the cache that are in the listing being built.

Usage: python3 listed_keys.py META_DB OUT_TXT RAW_DIR [RAW_DIR...]
Needs: inv (metadata_files.py). One key per line. The readers of the cache (raw_files.iter_raw,
file_headers.py, report_errors.py) skip every cached object that is not in this file.
"""
import os
import sys

import duckdb

con = duckdb.connect(sys.argv[1], read_only=True)
cached = set()
for raw in sys.argv[3:]:
    index = os.path.join(raw, "index.tsv")
    if os.path.exists(index):
        for line in open(index):
            parts = line.split("\t")
            if len(parts) > 1:
                cached.add(parts[1])
con.execute("create temp table cached(key varchar)")
con.executemany("insert into cached values (?)", [(key,) for key in sorted(cached)])
keys = [row[0] for row in con.execute("select c.key from cached c semi join inv i on i.key = c.key order by 1").fetchall()]
with open(sys.argv[2], "w") as out:
    out.write("".join(key + "\n" for key in keys))
print(f"listed_keys: {len(keys)} of {len(cached)} cached objects are in this listing", file=sys.stderr)
