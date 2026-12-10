#!/usr/bin/env python3
"""Compare two listings of the bucket: what is new, changed and gone, by object and by folder.

    listing_diff.py OLD_PARQUET_GLOB NEW_PARQUET_GLOB [--json FILE] [--changed-keys FILE]

An object is the same when its key, size and ETag are the same. From the objects the diff derives
the folders an update cares about: results folders with new or changed run files, new results
folders, task folders, work folders and cache sessions that appeared or are gone. It reads the
two inventories' Parquet files only; it makes no request to the bucket.

--changed-keys writes the keys whose size or ETag differs, one per line. The fetcher and the
readers of its cache take that file: a cached copy of such a key is of the object before the
change, whatever its size.
"""
from __future__ import annotations

import argparse
import json
import sys

#: name -> a regular expression whose first group is the folder a key belongs to.
FOLDERS = {
    "results folders": r"^((?:[^/]+/){1,3}?results[^/]*/)",
    "task folders": r"^(.*?/[0-9a-f]{2}/[0-9a-f]{30}/)",
    "work folders": r"^(work/[^/]+/work-[^/]+/)",
    "cache sessions": r"^(\.cache/[^/]+/)",
}
MAX_DEPTH = 12


def connect(old: str, new: str):
    import duckdb

    connection = duckdb.connect()
    connection.execute(f"create view old as select key, size, etag from read_parquet('{old}')")
    connection.execute(f"create view new as select key, size, etag from read_parquet('{new}')")
    connection.execute("""create table diff as
        select coalesce(n.key, o.key) key, n.size new_size, o.size old_size,
               case when o.key is null then 'new' when n.key is null then 'gone'
                    when n.size is distinct from o.size or n.etag is distinct from o.etag then 'changed' else 'same' end state
        from new n full outer join old o on n.key = o.key""")
    return connection


def summary(connection) -> dict:
    """Counts and bytes by object state, and counts by folder class."""
    out: dict = {"objects": {}, "folders": {}}
    for state, count, new_bytes, old_bytes in connection.execute(
            "select state, count(*), coalesce(sum(new_size), 0), coalesce(sum(old_size), 0) from diff group by 1 order by 1").fetchall():
        out["objects"][state] = {"count": count, "bytes": int(old_bytes if state == "gone" else new_bytes)}
    for name, pattern in FOLDERS.items():
        appeared, gone, kept = connection.execute(f"""
            with f as (select regexp_extract(key, '{pattern}', 1) folder, bool_or(state <> 'gone') now, bool_or(state <> 'new') before
                       from diff group by 1 having folder <> '')
            select count(*) filter (where now and not before), count(*) filter (where before and not now), count(*) filter (where now and before) from f""").fetchone()
        out["folders"][name] = {"appeared": appeared, "gone": gone, "in both": kept}
    runs = connection.execute(r"""
        select count(distinct regexp_extract(key, '^(.*?/)pipeline_info/', 1)) from diff
        where state in ('new', 'changed') and key like '%/pipeline_info/%'""").fetchone()[0]
    out["folders"]["folders with new or changed run files"] = {"count": runs}
    return out


def touched_folders(connection) -> set[str]:
    """Every folder that has a new or changed object somewhere under it, each ending in a slash."""
    folders: set[str] = set()
    for depth in range(1, MAX_DEPTH + 1):
        rows = connection.execute(f"""
            select distinct array_to_string(list_slice(string_split(key, '/'), 1, {depth}), '/') || '/'
            from diff where state in ('new', 'changed') and length(key) - length(replace(key, '/', '')) >= {depth}""").fetchall()
        if not rows:
            break
        folders.update(row[0] for row in rows)
    return folders


def changed_keys(connection) -> list[str]:
    """The keys in both listings whose size or ETag differs."""
    return [row[0] for row in connection.execute("select key from diff where state = 'changed' order by 1").fetchall()]


def report(result: dict) -> str:
    lines = ["objects:"]
    for state in ("new", "changed", "gone", "same"):
        entry = result["objects"].get(state, {"count": 0, "bytes": 0})
        lines.append(f"  {state:<8} {entry['count']:>10,}  {entry['bytes']:>18,} bytes")
    lines.append("folders:")
    for name, counts in result["folders"].items():
        lines.append(f"  {name:<40} " + ", ".join(f"{count:,}" if what == "count" else f"{count:,} {what}" for what, count in counts.items()))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare two listings of the bucket.")
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--json", help="also write the summary and the touched folders to this file")
    parser.add_argument("--changed-keys", help="also write the changed keys to this file, one per line")
    args = parser.parse_args()
    connection = connect(args.old, args.new)
    result = summary(connection)
    print(report(result))
    if args.json:
        result["touched"] = sorted(touched_folders(connection))
        with open(args.json, "w") as handle:
            json.dump(result, handle)
    if args.changed_keys:
        with open(args.changed_keys, "w") as handle:
            handle.write("".join(key + "\n" for key in changed_keys(connection)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
