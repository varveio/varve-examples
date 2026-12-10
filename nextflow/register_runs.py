#!/usr/bin/env python3
"""Register the Nextflow runs found under a folder into Varve.

    register_runs.py SOURCE TARGET [options]

SOURCE  a local folder: a results prefix you have on disk, a mount of it, or a copy of only its
        run-information folders (fetch_run_files.py makes one from an S3 prefix).
TARGET  where SOURCE sits in Varve: STORAGE:PREFIX for a bucket (lab:results/), or the folder
        itself for a disk (./results).

Every folder under SOURCE that holds a pipeline_info/ folder is registered at the same relative
path under TARGET, with a description, tags and attributes of its latest recorded run: run name,
status, duration, CPU hours, work directory, failing process and message, software versions.
Nothing is assumed about the layout above pipeline_info/.

The script reads local files and calls `varve register`. It never reads or changes your storage,
and with --dry-run it changes nothing in the record either. Running it again updates the facts.
A description that someone has since changed is left as it is.

Exit status: 0 done, 1 no runs found, 2 bad arguments, 3 varve failed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_files  # noqa: E402

BATCH_BYTES = 800_000  # the server refuses a request body over 1 MiB
BATCH_ITEMS = 1000


def log(message: str) -> None:
    print(message, file=sys.stderr)


def digest(text: str) -> str:
    """A short fingerprint of a description, kept beside it to tell a later edit from our own text."""
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def varve(binary: str, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run([binary, *arguments], capture_output=True, text=True)


def recorded(binary: str, target: str) -> dict[str, dict]:
    """The paths already registered at or under TARGET, by path within the storage.

    Raises LookupError when the record cannot be read: without it the script cannot tell a
    description a person changed from its own, and must not write.
    """
    result = varve(binary, "find", target, "--all", "-o", "json")
    try:
        if result.returncode != 0:
            raise ValueError(result.stderr.strip())
        return {item["path"]: item for item in json.loads(result.stdout).get("items", [])}
    except (ValueError, KeyError, TypeError, AttributeError) as problem:
        raise LookupError(f"cannot read what is already registered under {target}: {str(problem)[:200] or 'unreadable answer'}") from None


def clear_stale_keys(items: list[dict], recorded_paths: list[str], existing: dict[str, dict]) -> int:
    """Set to null every tag and attribute this script wrote on a path before and does not write now.

    A folder whose run failed and then succeeded must lose its error.* attributes. Only the
    script's own keys are touched (run_files.OWN_TAGS and OWN_ATTRIBUTE_PREFIXES): a key a
    person added under another name stays.
    """
    cleared = 0
    for item, path in zip(items, recorded_paths, strict=True):
        before = existing.get(path) or {}
        for key in before.get("tags") or {}:
            if key in run_files.OWN_TAGS and key not in item["tags"]:
                item["tags"][key] = None
                cleared += 1
        for key in before.get("attributes") or {}:
            if key.startswith(run_files.OWN_ATTRIBUTE_PREFIXES) and key not in item["attributes"]:
                item["attributes"][key] = None
                cleared += 1
    return cleared


def is_filesystem(binary: str, target: str) -> bool:
    """Whether TARGET is on a disk, where a folder's path has no trailing slash, and not in a bucket."""
    storage, colon, _ = target.partition(":")
    if not colon or "/" in storage or storage.startswith("."):
        return True  # a local path
    result = varve(binary, "storage", "show", storage, "-o", "json")
    if result.returncode != 0:
        raise LookupError(f"{storage} is not a Filesystem or Bucket in the record; add it with `varve storage add`")
    return json.loads(result.stdout).get("kind") == "filesystem"


def keep_human_descriptions(items: list[dict], recorded_paths: list[str], existing: dict[str, dict]) -> int:
    """Drop the description from each item whose recorded description is not the one this script wrote.

    The script stores a fingerprint of the text it writes in `description.digest`. A recorded
    description with another fingerprint, or with none, was written or edited by someone else.
    """
    kept = 0
    for item, path in zip(items, recorded_paths, strict=True):
        before = existing.get(path) or {}
        text = before.get("description")
        if "description" in item:
            item["attributes"]["description.digest"] = digest(item["description"])
        if text and (before.get("attributes") or {}).get("description.digest") != digest(text):
            item.pop("description", None)
            # The words are a person's now: say so, and drop the fingerprint of the script's text.
            item["attributes"]["description.source"] = "hand-written"
            item["attributes"].pop("description.digest", None)
            kept += 1
    return kept


def register(binary: str, target: str, items: list[dict], dry_run: bool) -> list[dict]:
    """Send one batch to `varve register -f` and return its per-item answers. Raises RuntimeError on failure."""
    command = [binary, "register", target, "-f", "-", "-o", "json"] + (["--dry-run"] if dry_run else [])
    result = subprocess.run(command, input=json.dumps({"items": items}), capture_output=True, text=True)
    try:
        answers = json.loads(result.stdout).get("items", [])
    except ValueError:
        answers = []
    problems = [f"{answer.get('path')}: {answer['error'].get('message')}" for answer in answers if answer.get("error")]
    if result.returncode != 0 or problems:
        raise RuntimeError("\n".join(problems) or result.stderr.strip() or "varve register failed")
    return answers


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], usage="register_runs.py SOURCE TARGET [options]")
    parser.add_argument("source", metavar="SOURCE", help="local folder to search for run-information folders")
    parser.add_argument("target", metavar="TARGET", help="where SOURCE sits in Varve: STORAGE:PREFIX, or a local folder")
    parser.add_argument("--info-dir", default="pipeline_info", metavar="NAME",
                        help="name of the folder Nextflow's run files are in (default: pipeline_info)")
    parser.add_argument("--param", action="append", default=[], metavar="NAME",
                        help="also copy this parameter's value as the attribute params.NAME (repeatable). "
                             f"Copied by default: {', '.join(run_files.DEFAULT_PARAMS)}. Nothing else in a params file is read into the record")
    parser.add_argument("--no-params", action="store_true", help="copy no parameter values at all")
    parser.add_argument("--nf-core", action="store_true",
                        help="for runs of nf-core pipelines, also tag the pipeline and release (nf-core.pipeline, nf-core.release, nf-core.ref) "
                             "and link the release's output docs, from the run's own report and versions file; fetches nothing")
    parser.add_argument("--items", metavar="FILE", help="also write the registration items to FILE")
    parser.add_argument("--dry-run", action="store_true", help="show what would change; write nothing to the record")
    parser.add_argument("--varve", default=os.environ.get("VARVE_BIN", "varve"), metavar="BIN",
                        help="the varve binary (default: $VARVE_BIN, else varve on PATH)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return 2 if stop.code else 0

    if not os.path.isdir(args.source):
        log(f"error: {args.source} is not a folder")
        return 2
    allow = () if args.no_params else tuple(dict.fromkeys([*run_files.DEFAULT_PARAMS, *args.param]))
    folders = run_files.find_run_folders(args.source, args.info_dir)
    launches = sum(len(folder.runs) for folder in folders)
    log(f"found {len(folders)} folders with a {args.info_dir}/, holding {launches} recorded runs")
    if not folders:
        log(f"nothing to register: no {args.info_dir}/ folder with a report or trace under {args.source}")
        return 1

    items = [run_files.folder_item(folder, allow, nf_core=args.nf_core) for folder in folders]
    try:
        if is_filesystem(args.varve, args.target):
            for item in items:
                item["path"] = item["path"].rstrip("/")
        elif not args.target.endswith((":", "/")):
            args.target += "/"  # a bucket prefix names a folder only with its slash
        # A dry run first: it checks every item and says where each lands in the storage.
        groups = batches(items)
        landed = [answer["path"] for group in groups for answer in register(args.varve, args.target, group, True)]
    except (LookupError, RuntimeError, OSError) as problem:
        log(f"error: {problem}")
        return 3

    try:
        existing = recorded(args.varve, args.target)
    except LookupError as problem:
        log(f"error: {problem}")
        return 3
    kept = keep_human_descriptions(items, landed, existing)
    cleared = clear_stale_keys(items, landed, existing)
    if cleared:
        log(f"cleared {cleared} keys an earlier run of this script wrote and the latest recorded run no longer has")
    if kept:
        log(f"kept {kept} descriptions that were changed since this script wrote them")
    if args.items:
        with open(args.items, "w") as handle:
            json.dump({"items": items}, handle, indent=1, sort_keys=True)
            handle.write("\n")
        log(f"wrote {args.items}")

    counts: dict[str, int] = {}
    storage, colon, _ = args.target.partition(":")
    shown = f"{storage}:" if colon and "/" not in storage and not storage.startswith(".") else ""
    try:
        for group in batches(items):
            for answer in register(args.varve, args.target, group, args.dry_run):
                counts[answer["status"]] = counts.get(answer["status"], 0) + 1
                print(f"{answer['status']:<10} {shown}{answer['path']}", flush=True)
    except (RuntimeError, OSError) as problem:
        log(f"error: {problem}")
        log("error: varve register failed; nothing more was sent")
        return 3
    summary = ", ".join(f"{number} {status}" for status, number in sorted(counts.items()))
    log(("dry run, nothing written: " if args.dry_run else "done: ") + summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
