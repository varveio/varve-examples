"""Which folders a listing holds objects under.

A record names other folders in attributes (a run's work directory, a failing task's directory).
Work directories appear to leave the bucket after about 30 days, so many of those folders are
not in the listing. This module answers, for a set of folder paths, how many objects the
listing has under each, reading the inventory's Parquet files once per path depth.
"""
from __future__ import annotations

import glob
import os

BUCKET_URI = "s3://nf-core-awsmegatests/"
FUSION_MOUNT = "/fusion/s3/nf-core-awsmegatests/"

#: Attributes whose value names a folder of the bucket, which the Varve UI shows as a link.
LINK_KEYS = ("nextflow.work-dir", "error.task-dir", "nextflow.results-folder")


def folder_path(value: object) -> str | None:
    """A link attribute's value as a folder path within the bucket, or None if it names no folder of this bucket."""
    if not isinstance(value, str) or not value:
        return None
    for prefix in (BUCKET_URI, FUSION_MOUNT):
        if value.startswith(prefix):
            return value[len(prefix):].rstrip("/") + "/"
    if "://" in value or value.startswith("/"):
        return None
    return value.rstrip("/") + "/"


def inventory_parquet(home: str, inventory_id: str | None = None) -> str | None:
    """The Parquet files of an inventory in a Varve home, as a glob, or None when the home has none.

    A home can hold several listings. Pass the id of the one in use (the storage's
    `inventory_id`); without it the home must hold exactly one.
    """
    found = sorted(glob.glob(os.path.join(home, "inventories", "*", inventory_id or "inv_*", "data")))
    if not found or (inventory_id is None and len(found) > 1):
        if len(found) > 1:
            raise ValueError(f"{home} holds {len(found)} listings: say which one is in use")
        return None
    return os.path.join(found[0], "*.parquet")


def objects_under(parquet_glob: str, folders: set[str]) -> dict[str, int]:
    """The number of objects the listing holds under each folder (a path ending in a slash), or at each key (any other path)."""
    import duckdb

    counts = dict.fromkeys(folders, 0)
    if not folders:
        return counts
    connection = duckdb.connect()
    # A registered path that does not end in a slash is one object: it is there if its key is.
    objects = sorted(path for path in folders if not path.endswith("/"))
    if objects:
        connection.execute("create table single(key varchar)")
        connection.executemany("insert into single values (?)", [(path,) for path in objects])
        counts.update(connection.execute("select key, count(*) from read_parquet(?) where key in (select key from single) group by 1", [parquet_glob]).fetchall())
    folders = {path for path in folders if path.endswith("/")}
    if not folders:
        return counts
    connection.execute("create table wanted(folder varchar)")
    connection.executemany("insert into wanted values (?)", [(folder,) for folder in sorted(folders)])
    for depth in sorted({folder.count("/") for folder in folders}):
        rows = connection.execute(
            f"""select w.folder, l.objects
                from (select folder from wanted where length(folder) - length(replace(folder, '/', '')) = {depth}) w
                join (select array_to_string(list_slice(string_split(key, '/'), 1, {depth}), '/') || '/' folder, count(*) objects
                      from read_parquet(?) where length(key) - length(replace(key, '/', '')) >= {depth} group by 1) l using (folder)""",
            [parquet_glob]).fetchall()
        counts.update(rows)
    connection.close()
    return counts
