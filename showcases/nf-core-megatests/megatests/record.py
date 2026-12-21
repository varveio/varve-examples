"""Talk to a Varve record through the varve binary, with the cloud out of reach.

Every tool of the showcase that touches a record goes through `Record`. It runs the binary with
no credentials, the metadata service disabled and a proxy that refuses every connection, so no
command here can list or read a bucket, whatever the record's settings say.
"""
from __future__ import annotations

import collections
import json
import os
import re
import subprocess
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(os.path.dirname(HERE), "data", "record-settings.json")

_DROP = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "AWS_CA_BUNDLE")
_OFFLINE = {
    "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
    "AWS_CONFIG_FILE": os.devnull,
    "AWS_EC2_METADATA_DISABLED": "true",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9",
}


class VarveError(RuntimeError):
    """A varve command failed."""


def settings() -> dict:
    """The record's settings: the storage, its display settings and its saved views (data/record-settings.json)."""
    with open(SETTINGS) as handle:
        return json.load(handle)


def view_query(search: dict[str, str]) -> str:
    """A view's address as the Varve UI stores it: the page's search string, without its `?`."""
    return urllib.parse.urlencode(search)


def display_attributes(config: dict, answers: dict[str, str] | None = None) -> dict[str, str]:
    """The `ui.*` attributes the storage root carries: saved views, featured tag keys, header attributes.

    A view is `{"title", "question"?, "answer"?, "note"?, "order", "query"}`. The order is the
    settings file's. `answers` gives each view's one-line answer by slug (see view_answer).
    """
    attributes = {}
    for order, view in enumerate(config["views"], 1):
        value = {"title": view["title"]}
        if view.get("question"):
            value["question"] = view["question"]
        if (answers or {}).get(view["slug"]):
            value["answer"] = answers[view["slug"]]
        if view.get("note"):
            value["note"] = view["note"]
        value.update(order=order, query=view_query(view["search"]))
        attributes[f"ui.view.{view['slug']}"] = json.dumps(value, ensure_ascii=False)
    attributes["ui.featured-tags"] = json.dumps(config["featured_tags"])
    attributes["ui.header-attributes"] = json.dumps(config["header_attributes"])
    return attributes


def without_answers(attributes: dict) -> dict:
    """Root attributes with each view's `answer` left out: answers are figures of a build, not settings."""
    out = dict(attributes)
    for key, value in attributes.items():
        if key.startswith("ui.view.") and isinstance(value, str):
            try:
                view = json.loads(value)
            except ValueError:
                continue
            if isinstance(view, dict) and "answer" in view:
                del view["answer"]
                out[key] = json.dumps(view, ensure_ascii=False)
    return out


def human_bytes(count: float) -> str:
    """Bytes in binary units as the Varve UI rounds them: 6.5 TiB, 17 TiB, 895 GiB."""
    value = float(count)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if value < 1024 or unit == "PiB":
            return f"{value:.0f} {unit}" if value >= 10 or unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{count} B"


_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def short_day(time: str) -> str:
    """`2026-12-09T14:40:57` as `9 Dec`, whatever the locale."""
    return f"{int(time[8:10])} {_MONTHS[int(time[5:7]) - 1]}"


def view_answer(record: "Record", slug: str, view: dict) -> str | None:
    """A view's one-line answer, computed from the record so it cannot go stale.

    The settings file says how, in the view's `answer`:
      {"groups": KEY, "by": "size" | "paths", "total": bool, "prefix": TEXT}   the two leading values of a tag, and how many more
      {"top": FIELD, "noun": …, "lead": …, "label": […], "unit": …}   how many paths match, and the first by FIELD
      {"count": ATTRIBUTE_KEY, "noun": NOUN}   how many matches carry the attribute, the two most frequent values of an attribute among the matches, and how many more
      {"text": TEXT}   a fixed line, for a view that selects one folder
    Returns None when the view has no `answer`, or this varve has no query language.
    """
    spec = view.get("answer")
    if not spec or not record.has_query():
        return None
    if "count" in spec:  # an attribute's values among the matches, by how many paths carry each
        tally = collections.Counter(str((item.get("attributes") or {}).get(spec["count"]))
                                    for item in record.json("find", f"{slug}:", "-q", view["search"]["q"], "--all")["items"]
                                    if (item.get("attributes") or {}).get(spec["count"]) is not None)
        ranked = sorted(tally.items(), key=lambda pair: (-pair[1], pair[0]))
        parts = [f"{value} {count:,}" for value, count in ranked[:2]] + ([f"{len(ranked) - 2} more"] if len(ranked) > 2 else [])
        if parts and spec.get("noun"):
            parts.insert(0, f"{sum(tally.values()):,} {spec['noun']}")
        return " · ".join(parts) or None
    if "text" in spec:
        return spec["text"]  # a view of one folder: its card says what the view is, not how a run went
    query = view["search"].get("q")
    base = ["find", f"{slug}:"] + (["-q", query] if query else [])
    if "groups" in spec:
        by = spec.get("by", "size")
        field = "size_bytes" if by == "size" else "path_count"
        show = human_bytes if by == "size" else (lambda count: f"{count:,}")
        found = record.json(*base, "--group-by", spec["groups"], "--group-sort", by, "--group-limit", "1000")
        group = found["groups"][spec["groups"]]
        if by == "size" and any(value.get("without_stored_totals_count") or value.get("size_bytes") is None for value in group["values"]):
            # A size Varve does not know is null, never 0 B. Varve 0.4 sizes a group from the stored
            # totals of the inventory in use, which only an analysis writes.
            raise VarveError(f"{spec['groups']}: a size is unknown; if the inventory in use has no stored totals, run `varve inventory analyze {slug}`")
        values = [value for value in group["values"] if value.get("value") not in (None, "")]
        untagged = len(group["values"]) - len(values)
        values.sort(key=lambda value: (-(value.get(field) or 0), value["value"]))
        parts = [f"{value['value']} {show(value.get(field) or 0)}" for value in values[:2]]
        more = max(group.get("total_values", len(group["values"])) - untagged, len(values)) - len(parts)
        if more > 0:
            parts.append(f"{more} more")
        if spec.get("total"):
            parts.insert(0, f"{show(sum(value.get(field) or 0 for value in values))} in all")
        return (f"{spec['prefix']}: " if spec.get("prefix") and parts else "") + " · ".join(parts) or None
    found = record.json(*base, "--sort", spec["top"], "--reverse", "-L", "1")
    if not found.get("items"):
        return None
    first = found["items"][0]
    if spec["top"].startswith("@"):
        number = (first.get("attributes") or {}).get(spec["top"][1:])
    else:
        number = (((first.get("observation") or {}).get("subtree")) or {}).get("size_bytes")
    labels = []
    for source in spec.get("label", []):
        kind, _, key = source.partition(":")
        value = ((first.get("effective_tags") or {}).get(key) or {}).get("value") if kind == "tag" else (first.get("attributes") or {}).get(key)
        if value:
            labels.append(str(value))
    answer = f"{found['total']:,} {spec.get('noun', 'paths')}"
    if number is not None:
        if isinstance(number, str):
            text = short_day(number)
            answer += f" · {spec.get('lead', 'first')}: {', '.join([' '.join(labels), text]) if labels else text}"
            return answer
        if spec["top"] == "size" or spec["top"].endswith("-bytes"):
            text = human_bytes(number)
        else:
            text = f"{number:,} {spec.get('unit', '')}".strip()
        answer += f" · {spec.get('lead', 'first')}: {' '.join(labels + [text])}"
    return answer


def view_answers(record: "Record", slug: str, config: dict) -> dict[str, str]:
    """Every view's answer by slug, for the views that have one."""
    answers = {view["slug"]: view_answer(record, slug, view) for view in config["views"]}
    return {key: value for key, value in answers.items() if value}


class Record:
    """One Varve home, read and written through the binary."""

    def __init__(self, home: str, binary: str | None = None):
        self.home = os.path.abspath(home)
        self.binary = binary or os.environ.get("VARVE_BIN", "varve")
        self.env = {name: value for name, value in os.environ.items() if name not in _DROP}
        self.env.update(_OFFLINE, VARVE_HOME=self.home)

    def run(self, *arguments: str, stdin: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
        result = subprocess.run([self.binary, *arguments], input=stdin, capture_output=True, text=True, env=self.env)
        if check and result.returncode != 0:
            raise VarveError(f"varve {' '.join(arguments[:3])}…: {result.stderr.strip() or result.stdout.strip()[:400]}")
        return result

    def json(self, *arguments: str, stdin: str | None = None):
        """Run a command and read its JSON. A read that varve canceled (a grouped total on a busy machine can pass its deadline) is tried three times."""
        for attempt in range(3):
            result = self.run(*arguments, "-o", "json", stdin=stdin, check=False)
            if result.returncode == 0:
                return json.loads(result.stdout)
            if not re.search(r'"CANCELL?ED"', result.stderr + result.stdout) or attempt == 2:  # Varve spells its code either way, by release
                raise VarveError(f"varve {' '.join(arguments[:3])}…: {result.stderr.strip() or result.stdout.strip()[:400]}")
            time.sleep(5 * (attempt + 1))

    def version(self) -> dict[str, str]:
        lines = self.run("version").stdout.splitlines()
        info = {"version": lines[0].removeprefix("varve ").strip()}
        for line in lines[1:]:
            key, colon, value = line.partition(": ")
            if colon:
                info[key] = value.strip()
        return info

    def has_query(self) -> bool:
        """Whether this varve has the query language (`find --query`), which v0.1.0 lacks."""
        return "--query" in self.run("find", "--help").stdout

    def storages(self) -> list[dict]:
        return self.json("storage", "list")["items"]

    def storage(self, slug: str) -> dict | None:
        return next((storage for storage in self.storages() if storage["slug"] == slug), None)

    def paths(self, slug: str) -> list[dict]:
        """Every registered path of a storage, as the CLI prints them, sorted by path."""
        return sorted(self.json("find", f"{slug}:", "--all")["items"], key=lambda item: item["path"])


STORAGE_FIELDS = ("uri", "slug", "kind", "anonymous", "live_listing", "inventory_retention", "pricing", "settings")


def export_storage(record: Record, slug: str) -> dict:
    """The storage's settings that a rebuild must reproduce, and whether an inventory is in use."""
    storage = record.storage(slug)
    if storage is None:
        raise VarveError(f"no storage called {slug} in the record")
    out = {name: storage.get(name) for name in STORAGE_FIELDS}
    out["inventory_in_use"] = bool(storage.get("inventory_use"))
    out["inventory_digest"] = (storage.get("inventory_use") or {}).get("manifest_digest")
    return out


def export_items(record: Record, slug: str) -> list[dict]:
    """A record's registered paths in the shape the build writes, plus what the listing measured.

    Each item has path, description, tags (those set on the path, not inherited), attributes,
    and `measured`: files and bytes from the inventory in use. Times, IDs and the storage's
    slug are left out, so two records made at different times compare equal when they hold
    the same things.
    """
    items = []
    for path in record.paths(slug):
        subtree = ((path.get("observation") or {}).get("subtree")) or {}
        item = {"path": path["path"], "tags": path.get("tags") or {}, "attributes": path.get("attributes") or {}}
        if path.get("description"):
            item["description"] = path["description"]
        if subtree:
            item["measured"] = {"files": subtree.get("file_count"), "bytes": subtree.get("size_bytes")}
        items.append(item)
    return items


def read_items(path: str) -> list[dict]:
    """Read an items file: a JSON list, plain or gzipped."""
    import gzip
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: str, data) -> None:
    """Write JSON the same way every time: sorted keys, no spaces, UTF-8, one trailing newline."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        handle.write("\n")


def bucket_slug(record: Record, slug: str | None = None) -> str:
    """The slug asked for, or that of the only bucket in the record."""
    if slug:
        return slug
    buckets = [storage["slug"] for storage in record.storages() if storage["kind"] == "bucket"]
    if len(buckets) != 1:
        raise VarveError(f"the record holds {len(buckets)} buckets; name one with --storage")
    return buckets[0]


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Export a record's registered paths (OUT) and its storage settings (OUT.storage.json).")
    parser.add_argument("home", help="the Varve home to read")
    parser.add_argument("out", help="the JSON file to write")
    parser.add_argument("--storage", default=None, help="the storage's slug (default: the only bucket in the record)")
    args = parser.parse_args()
    source = Record(args.home)
    slug = bucket_slug(source, args.storage)
    exported = export_items(source, slug)
    write_json(args.out, exported)
    write_json(args.out + ".storage.json", export_storage(source, slug))
    print(f"export: {len(exported)} paths of {slug} written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
