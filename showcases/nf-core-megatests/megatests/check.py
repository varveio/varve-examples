#!/usr/bin/env python3
"""Check a loaded record before it is packed. Any failed check fails the build.

    check.py HOME [--settings FILE]

The checks, each printed with its result:

  storage      the storage has the slug of the settings file, live listing is off, reads are
               anonymous, and an inventory is in use (skipped with a note when the settings say
               "inventory": false, as the test fixture's do)
  expect       path, file and byte counts match the settings file's "expect", where it has one
  views        every saved view is on the root with the answer the record gives now, reads as
               the Varve UI reads it, uses the query
               language (no retired address forms), differs from every other view, and its
               query matches at least one path (a varve without the query language cannot run
               the queries: that fails the check where the settings say "require_query")
  start        the folder the storage's description names to start with is registered, its latest
               recorded run failed in a named task, its work and task directories are linked,
               and `varve summary` sums it up in the number of layouts (0.4: patterns) the description says
  runs         no run (name and session) is the latest recorded run of two folders, so a total
               of nextflow.cpu-hours counts no run twice
  outcome      a folder's nextflow.latest-status and its description agree, and only a failed
               run carries error attributes
  run-facts    no fact of a run is a tag (outcome, failure class, Nextflow version, Fusion,
               parameters): tags flow down and totals by tag add bytes. Every failure class
               names its basis
  links        every nextflow.work-dir, error.task-dir and nextflow.results-folder names a folder
               the inventory holds objects under (skipped without an inventory)
  nesting      no registered folder inherits a tag about content (tool, module, data.kind,
               data.format) from an output or task folder above it
  describes    no description the pipeline wrote states a size or a count, and none on a results
               or task folder says how a run went: those are attributes
  wording      no description attributes a folder to "the run that wrote it", calls storage
               waste or safe to delete, and no description the pipeline wrote carries a known typo
  sources      every description names its source
  secrets      the record's database and its exported paths hold nothing the scan patterns find
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys
import tempfile
import urllib.parse

import record as rec
import scan

RETIRED = re.compile(r"(?:^|&)(?:ahas|tag|attr)=|(?:^|&)d?t\.[^=]+=|(?:^|&)a\.[^=]+=|sort=[a-z]+-(?:asc|desc)|sort=[at]:[^&]*:(?:asc|desc)")
RUN_TAGS = ("nextflow.run-outcome", "nextflow.failure", "nextflow.version", "seqera.fusion", "params.genome", "params.aligner")
FAILURE_BASES = ("exit-code", "message-pattern", "no-exit-code", "report-status")
RUN_KINDS = ("results-folder", "results-variant")
SOURCES = {"facts", "nf-core-docs", "nf-core-catalog", "ai-review", "hand-written"}
WORDING = re.compile(r"the run that wrote|\bwaste|safe to delete", re.I)
TYPOS = re.compile(r"peform")
SAYS = re.compile(r"(?:Latest recorded run(?: (?!failed|succeeded)\S+)?|One recorded run, which|The latest recorded here(?:, [^,]+,)?"
                  r"|runs \([^)]*\); the latest) (succeeded|failed|left no report)")


class Checks:
    def __init__(self) -> None:
        self.failed = 0

    def result(self, name: str, problems: list[str], note: str = "") -> None:
        if problems:
            self.failed += 1
            print(f"check: {name:<12} FAILED ({len(problems)})")
            for problem in problems[:10]:
                print(f"         {problem}")
        else:
            print(f"check: {name:<12} ok{'  ' + note if note else ''}")


def check_storage(storage: dict | None, wanted: dict) -> list[str]:
    if storage is None:
        return [f"no storage with the slug {wanted['slug']}"]
    problems = []
    if storage.get("live_listing"):
        problems.append("live listing is on: a server of this record could list the bucket")
    if wanted.get("anonymous") and not storage.get("anonymous"):
        problems.append("reads are not anonymous")
    if storage.get("uri") != wanted["uri"]:
        problems.append(f"the storage is {storage.get('uri')}, not {wanted['uri']}")
    if wanted.get("inventory", True) and not storage.get("inventory_use"):
        problems.append("no inventory is in use: the record has no listing to answer from")
    return problems


def check_views(record: rec.Record, slug: str, root: dict, config: dict) -> list[str]:
    problems = []
    attributes = root.get("attributes") or {}
    wanted = rec.display_attributes(config, rec.view_answers(record, slug, config))
    for key, value in wanted.items():
        if attributes.get(key) != value:
            stale = rec.without_answers({key: attributes.get(key)}) == rec.without_answers({key: value})
            problems.append(f"{key}: its answer is not what the record says now" if stale else f"{key} is not what the settings file says")
    for key in attributes:
        if key.startswith("ui.") and key not in wanted:
            problems.append(f"{key} is on the root and not in the settings file")
    seen: dict[str, str] = {}
    can_query = record.has_query()
    for key, value in sorted(attributes.items()):
        if not key.startswith("ui.view."):
            continue
        try:
            view = json.loads(value)
        except (TypeError, ValueError):
            problems.append(f"{key} is not JSON")
            continue
        query = view.get("query")
        if not isinstance(view.get("title"), str) or not view["title"].strip() or not isinstance(query, str) or query.startswith("?") or len(query.encode()) > 8192:
            problems.append(f"{key} would be left out by the UI (title or query)")
            continue
        if RETIRED.search(query):
            problems.append(f"{key} uses an address form the UI no longer reads")
        if query in seen:
            problems.append(f"{key} opens the same address as {seen[query]}")
        seen[query] = key
        search = dict(urllib.parse.parse_qsl(query))
        if search.get("q") and not can_query:
            if config.get("require_query"):
                problems.append(f"{key}: this varve has no query language, so the view's query was not run")
        elif search.get("q"):
            found = record.json("find", f"{slug}:", "-q", search["q"], "-L", "1")
            if not found.get("total"):
                problems.append(f"{key} matches no path")
    return problems


def check_start(record: rec.Record, slug: str, paths: list[dict], root: dict, start: dict) -> list[str]:
    """The folder the storage's description sends a visitor to is what the description says it is."""
    problems = []
    folder = next((path for path in paths if path["path"] == start["path"]), None)
    if start["path"] not in (root.get("description") or ""):
        problems.append(f"the storage's description does not name {start['path']}")
    if folder is None:
        return problems + [f"{start['path']} is not registered"]
    attributes = folder.get("attributes") or {}
    if attributes.get("nextflow.latest-status") != "failed" or not attributes.get("error.process"):
        problems.append(f"{start['path']}: its latest recorded run did not fail in a named task")
    for key in ("nextflow.work-dir", "error.task-dir"):
        if key not in attributes:
            problems.append(f"{start['path']}: no {key}, so a visitor cannot follow the link")
    summary = record.run("summary", f"{slug}:{start['path']}", check=False).stdout if start.get("layouts") else ""
    # Varve 0.3 says "N layouts hold", 0.4 "N patterns hold".
    if start.get("layouts") and not any(f"{start['layouts']} {word} hold" in summary for word in ("layouts", "patterns")):
        problems.append(f"{start['path']}: `varve summary` does not sum it up as {start['layouts']} layouts or patterns")
    return problems


def check_runs(paths: list[dict]) -> list[str]:
    holders = collections.defaultdict(list)
    for path in paths:
        attributes = path.get("attributes") or {}
        if "nextflow.cpu-hours" in attributes:
            holders[(attributes.get("nextflow.run-name"), attributes.get("nextflow.session"))].append(path["path"])
    return [f"run {name} is the latest recorded run of {len(where)} folders: {where[0]}, {where[1]}"
            for (name, _), where in sorted(holders.items(), key=str) if len(where) > 1 and name]


def check_outcome(paths: list[dict]) -> list[str]:
    problems = []
    for path in paths:
        tags, attributes = path.get("tags") or {}, path.get("attributes") or {}
        status = attributes.get("nextflow.latest-status")
        if tags.get("folder.kind") not in RUN_KINDS or status is None:
            continue
        if attributes.get("description.source") == "facts":
            said = SAYS.search(path.get("description") or "")
            if said and said.group(1).replace("left no report", "no-report") != status:
                problems.append(f"{path['path']}: the description says {said.group(1)}, latest status {status}")
        if status != "failed" and any(key.startswith("error.") for key in attributes):
            problems.append(f"{path['path']}: error attributes on a run that did not fail")
    return problems


def check_run_facts(paths: list[dict]) -> list[str]:
    """Facts of a folder's latest run are attributes. As tags they would flow to every folder below, and a
    total by tag would add those folders' bytes to "failed"."""
    problems = []
    for path in paths:
        tags, attributes = path.get("tags") or {}, path.get("attributes") or {}
        for key in RUN_TAGS:
            if key in tags:
                problems.append(f"{path['path']}: {key} is a tag; a fact of a run is an attribute")
        failure = attributes.get("nextflow.failure")
        if failure == "none" or (failure and attributes.get("nextflow.failure-basis") not in FAILURE_BASES):
            problems.append(f"{path['path']}: nextflow.failure={failure} without a basis that says what it was read from")
    return problems


def check_links(home: str, inventory_id: str | None, paths: list[dict]) -> tuple[list[str], str]:
    import listing_folders

    listing = listing_folders.inventory_parquet(home, inventory_id) if inventory_id else None
    if not listing:
        return [], "no inventory: not checked"
    wanted = {}
    for path in paths:
        for key in listing_folders.LINK_KEYS:
            folder = listing_folders.folder_path((path.get("attributes") or {}).get(key))
            if folder:
                wanted.setdefault(folder, (path["path"], key))
    present = listing_folders.objects_under(listing, set(wanted))
    problems = [f"{where}: {key} names {folder}, which holds no object in the listing" for folder, (where, key) in sorted(wanted.items()) if not present.get(folder)]
    return problems, f"{len(wanted):,} linked folders, all in the listing"


CONTENT_TAGS = ("tool", "module", "module.source", "data.kind", "data.format")


def check_nesting(paths: list[dict]) -> list[str]:
    kinds = {path["path"]: (path.get("tags") or {}).get("folder.kind") for path in paths}
    problems = []
    for path in paths:
        effective = path.get("effective_tags") or {}
        for key in CONTENT_TAGS:
            tag = effective.get(key) or {}
            if tag.get("inherited") and kinds.get(tag.get("inherited_from")) in ("output", "task"):
                problems.append(f"{path['path']}: inherits {key}={tag.get('value')} from {tag.get('inherited_from')}")
    return problems


STALE = re.compile(r"\b\d[\d,.]* (?:KiB|MiB|GiB|TiB)\b|\b[\d,]+ (?:files?|objects?|task folders?|task records?|empty folder markers?)\b")
RUN_WORDS = re.compile(r"Latest recorded run|recorded runs?\b|runs are recorded|It took|It failed|(?:succeeded|failed) on \d|Last error line")


def check_descriptions(paths: list[dict]) -> list[str]:
    """A description the pipeline wrote says what a path is: no size or count, and on run and task folders nothing about how a run went."""
    problems = []
    for path in paths:
        if (path.get("attributes") or {}).get("description.source") not in ("facts", "nf-core-docs", "nf-core-catalog"):
            continue
        text = path.get("description") or ""
        found = STALE.search(text)
        if not found and (path.get("tags") or {}).get("folder.kind") in (*RUN_KINDS, "task"):
            found = RUN_WORDS.search(text)
        if found:
            problems.append(f"{path['path']}: {found.group(0)!r}")
    return problems


def check_wording(paths: list[dict]) -> tuple[list[str], list[str]]:
    wording, sources = [], []
    for path in paths:
        text = path.get("description") or ""
        ours = (path.get("attributes") or {}).get("description.source") in ("facts", "nf-core-docs", "nf-core-catalog")
        found = WORDING.search(text) or (TYPOS.search(text) if ours else None)
        if found:
            wording.append(f"{path['path']}: {found.group(0)!r}")
        if path["path"] and text and (path.get("attributes") or {}).get("description.source") not in SOURCES:
            sources.append(f"{path['path']}: description.source is {(path.get('attributes') or {}).get('description.source')!r}")
    return wording, sources


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a loaded record. Exit 1 if any check fails.")
    parser.add_argument("home")
    parser.add_argument("--settings", default=rec.SETTINGS)
    parser.add_argument("--no-expect", action="store_true", help="do not compare the counts with the settings file: the record is of a newer listing")
    args = parser.parse_args()
    with open(args.settings) as handle:
        config = json.load(handle)
    if args.no_expect:
        config.pop("expect", None)
    record = rec.Record(args.home)
    slug = config["storage"]["slug"]
    checks = Checks()
    try:
        storage = record.storage(slug)
        checks.result("storage", check_storage(storage, config["storage"]),
                      "live listing off" + ("" if config["storage"].get("inventory", True) else "; no inventory expected"))
        if storage is None:
            return 1
        paths = record.paths(slug)
        root = next((path for path in paths if path["path"] == ""), {})

        expect, problems = config.get("expect") or {}, []
        measured = ((root.get("observation") or {}).get("subtree")) or {}
        actual = {"paths": len(paths) - 1, "files": measured.get("file_count"), "bytes": measured.get("size_bytes")}
        for key, value in expect.items():
            if actual.get(key) != value:
                problems.append(f"{key}: {actual.get(key)}, expected {value}")
        checks.result("expect", problems, f"{actual['paths']:,} registered paths below the root, {actual['files'] or 0:,} files, {actual['bytes'] or 0:,} bytes")

        checks.result("views", check_views(record, slug, root, config), f"{len(config['views'])} views")
        if config.get("start_folder") and record.has_query():
            checks.result("start", check_start(record, slug, paths, root, config["start_folder"]))
        checks.result("runs", check_runs(paths))
        checks.result("outcome", check_outcome(paths))
        checks.result("run-facts", check_run_facts(paths))
        links, note = check_links(record.home, storage.get("inventory_id"), paths)
        checks.result("links", links, note)
        checks.result("nesting", check_nesting(paths))
        checks.result("describes", check_descriptions(paths))
        wording, sources = check_wording(paths)
        checks.result("wording", wording)
        checks.result("sources", sources)

        with tempfile.TemporaryDirectory() as scratch:
            exported = os.path.join(scratch, "paths.json")
            rec.write_json(exported, paths)
            hits = scan.scan([os.path.join(record.home, "db"), exported])
        checks.result("secrets", [f"{os.path.basename(path)}: {name} ({count})" for path, name, count in hits], f"{len(scan.PATTERNS)} patterns")
    except rec.VarveError as problem:
        print(f"check: error: {problem}", file=sys.stderr)
        return 2
    print(f"check: {'FAILED' if checks.failed else 'passed'}", file=sys.stderr)
    return 1 if checks.failed else 0


if __name__ == "__main__":
    sys.exit(main())
