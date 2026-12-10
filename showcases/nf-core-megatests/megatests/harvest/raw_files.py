"""Shared helpers: unit parsing, raw-file access, DuckDB table writing."""
import html
import os
import re

UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
SIZES = {"B": 1, "KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30, "TB": 1 << 40, "PB": 1 << 50}


def seconds(s):
    """'1h 2m 3s' / '80ms' / '-' -> seconds (float) or None."""
    if s is None:
        return None
    s = s.strip()
    if not s or s == "-":
        return None
    if re.fullmatch(r"[0-9]+", s):  # raw milliseconds
        return int(s) / 1000.0
    parts = re.findall(r"([0-9.]+)\s*(ms|s|m|h|d)\b", s)
    if not parts:
        return None
    return sum(float(n) * UNITS[u] for n, u in parts)


def nbytes(s):
    """'1.2 GB' / '512 B' / raw int -> bytes or None."""
    if s is None:
        return None
    s = s.strip()
    if not s or s == "-":
        return None
    if re.fullmatch(r"[0-9]+", s):
        return int(s)
    m = re.fullmatch(r"([0-9.]+)\s*(B|KB|MB|GB|TB|PB)", s)
    return int(float(m.group(1)) * SIZES[m.group(2)]) if m else None


def pct(s):
    if s is None:
        return None
    s = s.strip().rstrip("%")
    try:
        return float(s)
    except ValueError:
        return None


def text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def run_dir(key):
    """Folder that holds pipeline_info/ (the run's outdir), else parent folder."""
    if "/pipeline_info/" in key:
        return key[: key.index("/pipeline_info/") + 1]
    return key.rsplit("/", 1)[0] + "/"


def results_folder(key):
    """<pipeline>/results-<x>/ (or <a>/<b>/results-<x>/ for nested layouts)."""
    m = re.match(r"^((?:[^/]+/){1,2}?results[^/]*/)", key)
    return m.group(1) if m else None


def listed_keys():
    """What the listing being built says of each cached key, or None for no filter.

    The cache outlives a listing: it can hold objects fetched for another one, older or newer.
    pipeline.py has listed_keys.py write, for every cached key that is in this build's listing,
    the listed size and ETag and whether a diff of two listings marks the key changed, to the
    file SHOWCASE_LISTED_KEYS names. Returns {key: (size, etag, changed)}.
    """
    path = os.environ.get("SHOWCASE_LISTED_KEYS")
    if not path or not os.path.exists(path):
        return None
    listed = {}
    with open(path) as handle:
        for line in handle:
            parts = line.rstrip("\n").split("\t")
            listed[parts[0]] = (parts[1], parts[2], parts[3] == "changed") if len(parts) >= 4 else (None, "", False)
    return listed


def names_listed_object(row, entry):
    """Whether a row of index.tsv is of the object the listing names: the same size and ETag.

    A report can be replaced by another of the same length, so the size alone does not say so.
    A row an earlier fetcher wrote has no ETag; it stands unless a diff marks its key changed.
    """
    size, etag, changed = entry
    if len(row) >= 9 and size is not None and row[7] != size:
        return False
    had = row[9] if len(row) >= 10 else ""
    if had and etag:
        return had == etag
    return not changed


def cache_rows(raw, listed):
    """The rows of a cache's index that a parser may read, and the rows it must not.

    Returns (fresh, stale). The fetcher stores a key and range in one place, so only the last row
    of a place describes the bytes there. A row is fresh when its key is in the listing and it is
    of the object the listing names; stale when the key is listed and the bytes are of another
    object. With no listing to compare with (`listed` is None) every last row is fresh.
    """
    last = {}
    with open(os.path.join(raw, "index.tsv")) as handle:
        for line in handle:
            row = line.rstrip("\n").split("\t")
            if len(row) >= 4 and row[3] in ("ok", "empty", "missing", "replaced"):
                last[row[2]] = row
    fresh, stale = [], []
    for row in last.values():
        if row[3] not in ("ok", "empty"):
            continue
        if listed is None:
            fresh.append(row)
        elif row[1] in listed:
            (fresh if names_listed_object(row, listed[row[1]]) else stale).append(row)
    return fresh, stale


def iter_raw(raw, kinds):
    """The cached objects of these kinds that are the ones the listing names: (kind, key, bytes)."""
    fresh, _ = cache_rows(raw, listed_keys())
    for row in fresh:
        if row[0] not in kinds:
            continue
        if row[3] == "ok":
            with open(os.path.join(raw, row[2]), "rb") as f:
                yield row[0], row[1], f.read()
        else:
            yield row[0], row[1], b""


def write_table(con, name, rows, cols):
    """rows: list of tuples; cols: list of (name, duckdb type)."""
    import pandas as pd
    df = pd.DataFrame(rows, columns=[c for c, _ in cols])
    for c, t in cols:
        if t in ("BIGINT", "INTEGER", "DOUBLE"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        elif t == "BOOLEAN":
            df[c] = df[c].astype("boolean")
        else:
            df[c] = df[c].astype("string")
    con.register("_df", df)
    sel = ", ".join(f'"{c}"::{t} as "{c}"' for c, t in cols)
    con.execute(f"create or replace table {name} as select {sel} from _df")
    con.unregister("_df")
    return len(df)
