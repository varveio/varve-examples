"""Add the listing's ETag to a fetch plan, so the fetcher can tell the object the listing names.

Usage: python3 plan_etags.py META_DB JOBS_TSV OUT_TSV
Needs: inv (metadata_files.py). Each line kind<TAB>key<TAB>size<TAB>range gains the ETag the
listing has for the key, or an empty field for a key the listing does not hold. No network access.
"""
import sys

import duckdb

con = duckdb.connect(sys.argv[1], read_only=True)
jobs = []
with open(sys.argv[2]) as handle:
    for line in handle:
        parts = line.rstrip("\n").split("\t")
        if len(parts) >= 4:
            jobs.append(parts[:4])
con.execute("create temp table wanted(key varchar)")
con.executemany("insert into wanted values (?)", [(key,) for key in sorted({job[1] for job in jobs})])
etags = dict(con.execute("select i.key, coalesce(i.etag, '') from inv i semi join wanted w on i.key = w.key").fetchall())
with open(sys.argv[3], "w") as out:
    for job in jobs:
        out.write("\t".join([*job, etags.get(job[1], "").strip('"')]) + "\n")
print(f"plan_etags: {sum(1 for job in jobs if etags.get(job[1]))} of {len(jobs)} jobs carry the listing's ETag", file=sys.stderr)
