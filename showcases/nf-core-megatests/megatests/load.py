#!/usr/bin/env python3
"""Load registration items into a Varve record, and set the storage's settings and views.

    load.py HOME ITEMS [--previous ITEMS] [--state FILE] [--dry-run] [--settings FILE]

HOME      the Varve home to write. Its storage is added if missing (adding lists nothing).
ITEMS     the items to load: a JSON list of {path, description, tags, attributes}.
--previous  the items the last load wrote (the --state file of that load). With it, the load
          keeps every description that someone changed since, removes tags and attributes
          the last load set and this one does not, and unregisters paths that are gone.
--state   where to write the items as loaded, for the next load's --previous.
--only-changed  with --previous: send Varve only the items that differ from the last load.
--dry-run change nothing: ask Varve what each batch would do, and print the counts.

The load sets the storage's slug, turns live listing off, and writes the display settings from
data/record-settings.json (saved views, featured tag keys, header attributes) on the storage root. It
reads no storage: the binary runs with the cloud out of reach, and items never ask for a refresh.
Exit status: 0 done, 1 an item was refused, 2 bad arguments or a failed command.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys

import record as rec

BATCH_BYTES = 800_000  # the server refuses a request body over 1 MiB
BATCH_ITEMS = 1000


def log(message: str) -> None:
    print(f"load: {message}", file=sys.stderr)


def ensure_storage(record: rec.Record, wanted: dict, dry_run: bool) -> str:
    """Add the storage or bring its slug and live-listing setting to what the settings file says. Returns its slug."""
    found = next((storage for storage in record.storages() if storage.get("uri") == wanted["uri"]), None)
    if found is None:
        if dry_run:
            log(f"would add {wanted['uri']} as {wanted['slug']}")
            return wanted["slug"]
        command = ["storage", "add", wanted["uri"], "--s3-region", wanted["region"], "--slug", wanted["slug"]]
        command += ["--anonymous"] if wanted.get("anonymous") else []
        command += ["--no-live-listing"] if not wanted.get("live_listing", True) else []
        record.run(*command)
        log(f"added {wanted['uri']} as {wanted['slug']} (no inventory: sizes come from a listing)")
        return wanted["slug"]
    slug = found["slug"]
    changes = []
    if slug != wanted["slug"]:
        changes += ["--slug", wanted["slug"]]
    if found.get("live_listing") and not wanted.get("live_listing", True):
        changes += ["--no-live-listing"]
    if changes and dry_run:
        log(f"would edit storage {slug}: {' '.join(changes)}")
        return slug
    if changes:
        record.run("storage", "edit", slug, *changes)
        log(f"edited storage {slug}: {' '.join(changes)}")
    return wanted["slug"]


def root_item(items: dict[str, dict], config: dict, recorded_root: dict | None, answers: dict[str, str] | None = None) -> dict:
    """The storage root's item: its description, its plain attributes and the display settings."""
    root = {"path": "", "tags": {}, "attributes": {}}
    built = items.get("", {})
    if config.get("root_description") or built.get("description"):
        root["description"] = config.get("root_description") or built["description"]
    root["tags"].update(built.get("tags") or {})
    root["attributes"].update({key: value for key, value in (built.get("attributes") or {}).items() if not key.startswith("ui.")})
    root["attributes"].update(config.get("root_attributes") or {})
    display = rec.display_attributes(config, answers)
    root["attributes"].update(display)
    for key in (recorded_root or {}).get("attributes") or {}:
        if key.startswith("ui.") and key not in display:
            root["attributes"][key] = None  # a view or setting the settings file no longer has
    return root


def reconcile(items: dict[str, dict], previous: dict[str, dict], recorded: dict[str, dict]) -> tuple[int, int, list[str]]:
    """Keep changed descriptions, null the keys that are gone, and list the paths to unregister."""
    kept = removed_keys = 0
    for path, item in items.items():
        before, now = previous.get(path), recorded.get(path)
        if before is None or now is None:
            continue
        if path and (now.get("description") or "") != (before.get("description") or "") and "description" in item:
            del item["description"]
            item["attributes"].pop("description.source", None)
            kept += 1
        kept_here = "description" not in item
        for field in ("tags", "attributes"):
            for key in before.get(field) or {}:
                if key == "description.source" and kept_here:
                    continue  # the description is no longer ours to label
                if key not in item[field] and key in (now.get(field) or {}) and not (field == "attributes" and key.startswith("ui.")):
                    item[field][key] = None
                    removed_keys += 1
    gone = sorted(path for path in previous if path and path not in items and path in recorded)
    return kept, removed_keys, gone


def batches(items: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = [[]]
    size = 0
    for item in items:
        length = len(json.dumps(item)) + 2
        if out[-1] and (size + length > BATCH_BYTES or len(out[-1]) >= BATCH_ITEMS):
            out.append([])
            size = 0
        out[-1].append(item)
        size += length
    return [batch for batch in out if batch]


def main() -> int:
    parser = argparse.ArgumentParser(description="Load registration items into a Varve record.")
    parser.add_argument("home")
    parser.add_argument("items")
    parser.add_argument("--previous")
    parser.add_argument("--state")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only-changed", action="store_true", help="with --previous: send only the items that differ from the last load")
    parser.add_argument("--settings", default=rec.SETTINGS)
    args = parser.parse_args()

    with open(args.settings) as handle:
        config = json.load(handle)
    record = rec.Record(args.home)
    try:
        loaded = rec.read_items(args.items)
        items = {item["path"]: {"path": item["path"], "tags": dict(item.get("tags") or {}), "attributes": dict(item.get("attributes") or {}),
                                **({"description": item["description"]} if item.get("description") else {})} for item in loaded}
        slug = ensure_storage(record, config["storage"], args.dry_run)
        exists = record.storage(slug) is not None
        recorded = {path["path"]: path for path in record.paths(slug)} if exists else {}
        items[""] = root_item(items, config, recorded.get(""))

        gone: list[str] = []
        unchanged: set[str] = set()
        if args.previous:
            previous = {item["path"]: item for item in rec.read_items(args.previous)}
            if args.only_changed:
                unchanged = {path for path, item in items.items() if path and path in recorded and previous.get(path) is not None
                             and all(item.get(field) == previous[path].get(field) for field in ("description", "tags", "attributes"))}
            kept, removed_keys, gone = reconcile(items, previous, recorded)
            log(f"kept {kept} descriptions changed since the last load; removing {removed_keys} keys and {len(gone)} paths the build no longer has")

        ordered = [items[path] for path in sorted(items) if path and path not in unchanged]
        if unchanged:
            log(f"{len(unchanged)} items are as the last load left them and are not sent")
        counts: collections.Counter[str] = collections.Counter()
        refused = []
        if exists:
            for number, batch in enumerate(batches(ordered), 1):
                command = ["register", f"{slug}:", "-f", "-"] + (["--dry-run"] if args.dry_run else [])
                result = record.run(*command, "-o", "json", stdin=json.dumps({"items": batch}), check=False)
                answers = json.loads(result.stdout or "{}").get("items", [])
                if not answers:
                    raise rec.VarveError(result.stderr.strip() or f"batch {number} was refused")
                for answer in answers:
                    counts[answer["status"]] += 1
                    if answer.get("error"):
                        refused.append(f"{answer.get('path')}: {answer['error'].get('code')}")
            for path in gone:
                if not args.dry_run:
                    record.run("unregister", f"{slug}:{path}", "--force")
                counts["unregistered"] += 1
            # The root goes last: each view's answer is a figure of the paths just loaded.
            answers = rec.view_answers(record, slug, config)
            root = root_item(items, config, recorded.get(""), answers)
            command = ["register", f"{slug}:", "-f", "-"] + (["--dry-run"] if args.dry_run else [])
            answer = record.json(*command, stdin=json.dumps({"items": [root]}))["items"][0]
            counts[answer["status"]] += 1
            if answers:
                log(f"wrote {len(answers)} view answers on the root")
        else:
            counts["would be created"] = len(ordered) + 1
    except (rec.VarveError, OSError, ValueError) as problem:
        log(f"error: {problem}")
        return 2

    summary = ", ".join(f"{count} {status}" for status, count in sorted(counts.items()))
    log(("dry run, nothing written: " if args.dry_run else f"{len(ordered) + 1} items into {slug}: ") + summary)
    for line in refused[:20]:
        log(f"refused {line}")
    if args.state and not args.dry_run:
        rec.write_json(args.state, [{key: value for key, value in item.items() if key != "measured"} for item in loaded])
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main())
