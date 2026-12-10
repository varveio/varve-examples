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
    """The cached keys that are in the listing being built, or None for no filter.

    The cache outlives a listing: it can hold objects fetched for a newer one. pipeline.py writes
    the keys of this build's listing that are in the cache to the file SHOWCASE_LISTED_KEYS names,
    and every reader of the cache skips the rest, so a build is a function of its own listing.
    """
    path = os.environ.get("SHOWCASE_LISTED_KEYS")
    if not path or not os.path.exists(path):
        return None
    with open(path) as handle:
        return {line.rstrip("\n") for line in handle}


def iter_raw(raw, kinds):
    listed = listed_keys()
    for line in open(os.path.join(raw, "index.tsv")):
        p = line.rstrip("\n").split("\t")
        if len(p) < 4 or p[0] not in kinds or (listed is not None and p[1] not in listed):
            continue
        if p[3] == "ok":
            with open(os.path.join(raw, p[2]), "rb") as f:
                yield p[0], p[1], f.read()
        elif p[3] == "empty":
            yield p[0], p[1], b""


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
