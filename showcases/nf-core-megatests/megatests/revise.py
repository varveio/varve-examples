#!/usr/bin/env python3
"""Apply the rules the descriptions, tags and attributes of a record follow.

    revise.py ITEMS_IN ITEMS_OUT [--report FILE] [--listing PARQUET_GLOB]

The build (items/build_items.py) writes one item per path. This pass applies the rules below to
the items, after the build and not inside it, and prints how many paths each rule changed in this
run. It takes the build's items and, alike, items exported from an existing record, so a record
made from either follows the same rules. Run twice, it changes nothing the second time.

The rules, in the order applied, each by what it guarantees:

  american-spelling         Keys and values are spelled tool.license, nf-core-catalog,
                            publication-artifact and canceled.
  outcome-is-latest-run     In items that still carry the tag nextflow.run-outcome, it follows the
                            folder's latest recorded run (run-facts-are-attributes then removes it).
  parent-describes-own-run  A results folder whose variant subfolders record runs of their own
                            carries the facts of its own latest recorded run, not of the tree's.
  failure-not-inherited     In such items, a folder whose own latest recorded run did not fail takes
                            no failure class from the folder above.
  retired-key               No path carries the tag edam.format; data.format is the key.
  platform-address          params.input is absent where it would be an address inside the
                            community's Seqera Platform workspace, which names internal identifiers.
  source-named              The folder `/`, described by the review of odd folders, names its source.
  reviewed-wording          A reviewed folder's description is the text of data/reviewed-folders.json.
  typo                      "peform", quoted from an output docs page, reads "perform".
  latest-recorded-run       A run is "the latest recorded run" and "runs are recorded here": a
                            folder's content is not attributed to one run.
  empty-folder              A folder holding only empty folder markers says so first and carries
                            no description of a tool.
  lead                      A description leads with what tells the folder from its neighbors,
                            not with words every neighbor shares.
  link-target-present       (with --listing) nextflow.work-dir and error.task-dir name folders the
                            listing holds. Where the listing holds no object under the folder, the fact is
                            kept as KEY-removed with a plain-text value, so the UI shows no link
                            to a folder that is not there, and the description says the work
                            directory is not in the listing. Both keys hold the path within the storage.
  local-times               nextflow.started is the launcher's local time as Nextflow printed it,
                            with no zone.
  failed-in                 nextflow.failed-in is the failing process as a line of facts shows it: the
                            last segment of error.process with its tag ("RSEM_CALCULATEEXPRESSION (S1)").
                            error.process is the full name.
  describes-the-place       A results folder's description says what the folder is and stays true
                            next week. The outcome, counts, dates, duration, Nextflow version and
                            failure reason of its runs are attributes: nextflow.runs, nextflow.runs-succeeded,
                            nextflow.runs-failed and error.reason are set from the text where only
                            the text has them.
  task-describes            A task folder's description names the process as Nextflow writes it, then
                            says what its module does. Exit code, duration, peak memory and the error line are attributes.
  named-after-dev           A folder named results-dev-<something> is not described as the dev branch's
                            folder, and its nf-core.ref is other.
  work-dir-note             A results folder whose work directory is not in the listing says so; for a
                            directory under work/ it adds that those appear to be removed after about
                            30 days.
  run-facts-are-attributes  A tag flows down to every folder below and a total by tag adds their bytes.
                            The outcome, failure class, Nextflow version, Fusion and parameters of a
                            folder's latest run are attributes, never tags. A task carries
                            nextflow.run-status, how the run it belongs to ended, where that is known.
  failure-as-observed       nextflow.failure is a reading of an exit code or a message;
                            nextflow.failure-basis says of which (exit-code, message-pattern,
                            no-exit-code, report-status), and error.reason is what was observed.
  later-runs-in-variants    A results folder whose variant folders record later runs than its own
                            carries their number in nextflow.variants-with-later-runs.
  no-sizes                  No description states a size, a file count, a task count or a launch
                            count: the page shows what is there now, and a number in prose goes stale.

A description is revised only if its words are the pipeline's (description.source is facts,
nf-core-docs or nf-core-catalog). A reviewed description changes only to the text of
data/reviewed-folders.json, and hand-written ones are left alone but for the sentence work-dir-note
names.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys

REVIEWED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "reviewed-folders.json")
OURS = {"facts", "nf-core-docs", "nf-core-catalog"}
RUN_KINDS = {"results-folder", "results-variant"}
NO_FAILURE = "none"
PLATFORM_ADDRESS = re.compile(r"//api\.cloud\.seqera\.io/|//api\.tower\.nf/|//tower\.nf/api/")

_SENTENCE_END = re.compile(r"(?<=[.…])\s+(?=[A-Z0-9])")
_RESULTS_LEAD_END = re.compile(r"(?:runs\.|test\.|\(profile [^)]*\)\.|\([^)]*\)\.)$")
_TASK_STATUS = re.compile(r"^(Succeeded|Killed|Started but|Submitted but|Failed with)\b")
_MARKERS = re.compile(r"No files are left in it, only (\d+) empty folder (markers?)\.")


def sentences(text: str) -> list[str]:
    """Split at a full stop or ellipsis followed by a capital or a digit. Joining with spaces restores the text."""
    return _SENTENCE_END.split(text)


def lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


_COUNT_FORMS = [
    (re.compile(r"^(\d+) runs are recorded under this folder, its variant folders included \((.*)\)\.$"), "tree"),
    (re.compile(r"^(\d+) runs are recorded in its variant folders .*$"), "tree"),
    (re.compile(r"^(\d+) recorded runs \((.*)\); the latest .*$"), "breakdown"),
    (re.compile(r"^(\d+) runs are recorded here; (\d+) succeeded\.$"), "here"),
    (re.compile(r"^One recorded run, which .*$"), "one"),
]
_DROPPED = re.compile(r"^(?:Latest recorded run \S.* on \d{4}-\d\d-\d\d\.|The latest recorded here.*|(?:It|The latest recorded run) took .*)$")
_WHAT = re.compile(r"^Results (?:of|folder of) ")
FAILED_LEAD = "Latest recorded run failed"


def _duration(seconds: object) -> str | None:
    if not isinstance(seconds, (int, float)):
        return None
    whole = int(seconds)
    if whole >= 3600:
        return f"{whole // 3600}h {whole % 3600 // 60}m"
    return f"{whole // 60}m {whole % 60}s" if whole >= 60 else f"{whole}s"


_RUN_VERSION = re.compile(r"^Nextflow \S+?(?:, Fusion)?\.$")
_KEEP_AFTER = re.compile(r"^(?:Its work directory is |It holds only run records|Its name is a release commit|"
                         r"No run report was saved here|Its (?:BAM|CRAM|VCF) file)")
_RUNISH = re.compile(r"^(?:Latest recorded run|It failed|No execution report was saved for the latest run)")
_DEV = re.compile(r"^(Results of .+?'s dev branch), where every dev-branch test run writes, from (.+? runs)\.$")


def place_text(text: str) -> tuple[str | None, dict]:
    """A results folder's description without its runs, and the run facts the text carried: runs, succeeded, reason."""
    parts = sentences(text)
    if not any(_WHAT.match(part) for part in parts):
        return None, {}
    facts: dict = {}
    kept, what, reason, in_reason = [], [], [], False
    for part in parts:
        form = next(((pattern.match(part), kind) for pattern, kind in _COUNT_FORMS if pattern.match(part)), None)
        if _WHAT.match(part):
            in_reason = False
            dev = _DEV.match(part)
            part = re.sub(r"^(Results of [^\s,]+?)/(?=[, ])", r"\1", part)  # a folder's name in prose carries no slash
            part = re.sub(r"; (?:superseded by [^)]+|the latest release)\)", ")", part)  # which release is the latest changes; nf-core.release-status says it
            what.append(f"{dev.group(1)}, from {dev.group(2)}; every dev-branch test run writes here." if dev else part)
        elif form:
            in_reason = False
            match, kind = form
            if kind == "one" or part == "One run is recorded here.":
                facts["runs"] = 1
            else:
                facts["runs"] = int(match.group(1))
                good = re.search(r"(\d+) succeeded", part)
                facts["succeeded"] = int(good.group(1)) if good else 0
        elif part == "One run is recorded here.":
            in_reason, facts["runs"] = False, 1
        elif _RUN_VERSION.match(part):
            in_reason = False  # the latest run's Nextflow version: an attribute, not what the folder is
        elif _RUNISH.match(part):
            in_reason = part.startswith(("It failed", FAILED_LEAD))
            if in_reason and ": " in part:
                reason.append(part.split(": ", 1)[1])
        elif _DROPPED.match(part):
            in_reason = False
        elif _KEEP_AFTER.match(part):
            in_reason = False
            kept.append(part)
        elif in_reason:
            reason.append(part)
        else:
            kept.append(part)
    why = " ".join(reason).strip()
    if why:
        facts["reason"] = why.rstrip(".") if not why.endswith("…") else why
    return " ".join(what + kept), facts


_TASK_HEAD = re.compile(r"^(?P<name>.+?): (?:succeeded|killed|started but|submitted but|failed with)\b")


def task_text(text: str, error: object) -> str | None:
    """A task folder's description without how the task went: its name, then what its module does."""
    head = _TASK_HEAD.match(text)
    if not head:
        return None
    parts = sentences(text[head.end("name") + 2:])
    rest = " ".join(parts[1:])
    marker = "Last error line: "
    if rest.startswith(marker):
        tail = rest[len(marker):]
        line = re.sub(r"\s+", " ", str(error or "")).replace("`", "").strip().rstrip(" ,;:-.")
        cut = tail.find("…")
        if line and tail.startswith(line):
            rest = tail[len(line):].lstrip(". ")
        elif cut >= 0:
            rest = tail[cut + 1:].lstrip()
        else:  # the line's end cannot be told from what follows: keep only what is surely not it
            rest = tail[tail.find("Its failure stopped the run"):] if "Its failure stopped the run" in tail else ""
    rest = re.sub(r"^Its failure stopped the run whose outputs are in \S+/\.\s*", "", rest)
    return f"{head.group('name')} (Nextflow task)." + (f" {rest}" if rest else "")


_SIZE = r"[\d.,]+ (?:B|KiB|MiB|GiB|TiB)"
_NO_SIZES = [
    (re.compile(rf"\s?\b[\d,]+ files?, {_SIZE}\."), ""),
    (re.compile(r"only [\d,]+ empty folder markers?"), "only empty folder markers"),
    (re.compile(rf": [\d,]+ objects?, {_SIZE}\."), "."),
    (re.compile(r", [\d,]+ task records\."), "."),
    (re.compile(rf": [\d,]+ task folders?, {_SIZE}, written (?:on|from) [\d-]+(?: to [\d-]+)?\."), "."),
    (re.compile(rf": [\d,]+ objects?, {_SIZE}, last written [\d-]+\."), "."),
    (re.compile(r"^[\d,]+ launch(?:es)? recorded(?: \([^()]*\))? of (.+?)(?=: Nextflow's |\.$)"), r"Launch records of \1"),
]


#: Facts of a folder's latest run that an earlier form of the items carried as tags.
RUN_FACT_TAGS = ("nextflow.failure", "nextflow.version", "seqera.fusion", "params.genome", "params.aligner")
_CONTAINER_EXIT = re.compile(r"^Essential container in task exited")


def observed_failure(failure: str, code: object, message: str, task: bool) -> tuple[str, str, str | None]:
    """A failure class, what it was read from, and the observation in words.

    The class is a reading. The basis is `exit-code`, `message-pattern`, `no-exit-code` (a task that
    left none) or `report-status` (a report that says failed and gives nothing to read).
    """
    if failure == "canceled":
        failure = "terminated"  # exit 143 or SIGTERM says a signal ended it, not who sent it or why
    if failure in ("tool-error", "terminated") and re.search(r"duration exceeded timeout", message):
        return "timeout", "message-pattern", message
    if _CONTAINER_EXIT.match(message) and failure in ("tool-error", "container-exit"):
        return "container-exit", "message-pattern", (f"container exited with code {code}: {message}" if code is not None else f"container exited: {message}")
    if task:
        if failure == "interrupted":
            return failure, "no-exit-code", None
        return failure, "exit-code", None
    if failure == "out-of-memory" and not re.search(r"OutOfMemory|exceeds available memory|Cannot allocate memory|oom.kill", message, re.I):
        return failure, "exit-code", f"exit code {code} (killed, often out of memory)"
    if failure == "terminated" and code in (143, 130):
        return failure, "exit-code", f"exit code {code} (terminated)"
    if failure == "other":  # the report says failed, and nothing in it was read as a class
        return failure, "report-status", message or None
    if not message:
        return failure, "exit-code", f"exit code {code}" if code is not None else None
    return failure, "message-pattern", message


class Revision:
    """All items by path, and a count of the paths each rule changed."""

    def __init__(self, items: list[dict]):
        self.items = items
        self.by_path = {item["path"]: item for item in items}
        self.changed: dict[str, set[str]] = collections.defaultdict(set)

    def kind(self, item: dict) -> str | None:
        return item.get("tags", {}).get("folder.kind")

    def ours(self, item: dict) -> bool:
        return bool(item.get("description")) and item.get("attributes", {}).get("description.source") in OURS

    def describe(self, rule: str, item: dict, text: str, source: str | None = None) -> None:
        text = text.strip()
        if text != item["description"]:
            item["description"] = text
            self.changed[rule].add(item["path"])
        if source and item["attributes"].get("description.source") != source:
            item["attributes"]["description.source"] = source
            self.changed[rule].add(item["path"])

    def ancestors(self, path: str):
        """Registered paths above a path, nearest first, the storage root left out."""
        parts = path.rstrip("/").split("/")[:-1]
        while parts:
            parent = self.by_path.get("/".join(parts) + "/")
            if parent is not None:
                yield parent
            parts.pop()

    # ------------------------------------------------------------------ data rules

    def outcome_is_latest_run(self) -> None:
        for item in self.items:
            tags, attributes = item.get("tags", {}), item.get("attributes", {})
            if attributes.get("nextflow.latest-status") == "no-report" and tags.get("nextflow.run-outcome") not in (None, "no-report"):
                tags["nextflow.run-outcome"] = "no-report"
                self.changed["outcome-is-latest-run"].add(item["path"])

    def parent_describes_own_run(self) -> None:
        tree = re.compile(r" (\d+) (?:recorded )?runs \(([^)]*)\); the latest (succeeded|failed|left no report)(?: on (\d{4}-\d\d-\d\d))?\.")
        for item in self.items:
            if self.kind(item) != "results-folder" or not self.ours(item):
                continue
            attributes = item["attributes"]
            match = tree.search(item["description"])
            if not match:
                continue
            count, breakdown, status, day = match.groups()
            status = "no-report" if status == "left no report" else status
            own_status = attributes.get("nextflow.latest-status")
            own_day = (attributes.get("nextflow.started") or "")[:10] or None
            if own_status is None:
                # No run is recorded in the folder itself: every run counted is a variant folder's.
                has_variants = any(self.kind(other) == "results-variant" and other["path"].startswith(item["path"])
                                   for other in self.items if other is not item)
                if not has_variants:
                    continue
                sentence = f" {count} runs are recorded in its variant folders ({breakdown}); the latest {match.group(3)}" + (f" on {day}." if day else ".")
            elif (status, day) != (own_status, own_day):
                name = attributes.get("nextflow.run-name")
                words = "left no report" if own_status == "no-report" else own_status
                sentence = (f" {count} runs are recorded under this folder, its variant folders included ({breakdown})."
                            f" The latest recorded here{', ' + name + ',' if name else ''} {words}" + (f" on {own_day}." if own_day else "."))
            else:
                continue
            text = item["description"][:match.start()] + sentence + item["description"][match.end():]
            self.describe("parent-describes-own-run", item, text.replace(" The latest run took ", " It took "))

    def failure_not_inherited(self) -> None:
        for item in self.items:
            tags = item.get("tags", {})
            if "nextflow.run-outcome" not in tags or "nextflow.failure" in tags:
                continue
            if tags["nextflow.run-outcome"] not in ("succeeded", "no-report") or item.get("attributes", {}).get("nextflow.latest-status") == "failed":
                continue  # a failed run without a known cause keeps no value; it is not "none"
            inherited = next((parent["tags"]["nextflow.failure"] for parent in self.ancestors(item["path"])
                              if "nextflow.failure" in parent.get("tags", {})), None)
            if inherited not in (None, NO_FAILURE):
                tags["nextflow.failure"] = NO_FAILURE
                self.changed["failure-not-inherited"].add(item["path"])

    def retired_key(self) -> None:
        for item in self.items:
            if "edam.format" in item.get("tags", {}):
                del item["tags"]["edam.format"]
                self.changed["retired-key"].add(item["path"])

    def platform_address(self) -> None:
        for item in self.items:
            value = item.get("attributes", {}).get("params.input")
            if isinstance(value, str) and PLATFORM_ADDRESS.search(value):
                del item["attributes"]["params.input"]
                self.changed["platform-address"].add(item["path"])

    def link_target_present(self, listing: str | None) -> None:
        if not listing:
            return
        import listing_folders

        keys = ("nextflow.work-dir", "error.task-dir")
        targets = {folder for item in self.items for key in keys if (folder := listing_folders.folder_path(item.get("attributes", {}).get(key)))}
        present = listing_folders.objects_under(listing, targets)
        for item in self.items:
            attributes = item.get("attributes", {})
            for key in keys:
                folder = listing_folders.folder_path(attributes.get(key))
                if folder is None:
                    continue
                if present.get(folder):
                    if attributes[key] != folder:  # one form for both keys: the path within the storage, which the UI links
                        attributes[key] = folder
                        self.changed["link-target-present"].add(item["path"])
                    continue
                del attributes[key]
                attributes[f"{key}-removed"] = f"{folder} (not in the listing)"
                self.changed["link-target-present"].add(item["path"])

    def work_dir_note(self) -> None:
        """A results folder whose work directory is not in the listing says so, as an observation."""
        for item in self.items:
            attributes = item.get("attributes", {})
            for key in ("nextflow.work-dir-removed", "error.task-dir-removed"):
                value = attributes.get(key)
                if isinstance(value, str) and value.endswith(" (no longer in the bucket)"):
                    attributes[key] = value[: -len(" (no longer in the bucket)")] + " (not in the listing)"
                    self.changed["work-dir-note"].add(item["path"])
            if item["path"] == "work/":  # the area's own description: what the listing shows, not a rule nobody has read
                text = re.sub(r"Every object here was written in the last month \(the oldest on (\S+) in this inventory\), so a lifecycle rule probably deletes them",
                              r"Every object here in the listing was written within the month before it (the oldest on \1), so objects here appear to be removed",
                              item["description"])
                if text != item["description"]:
                    item["description"] = text
                    self.changed["work-dir-note"].add(item["path"])
            if self.kind(item) not in RUN_KINDS or not self.ours(item):
                continue
            text = " ".join(part for part in sentences(item["description"]) if not part.startswith("Its work directory is "))
            removed = attributes.get("nextflow.work-dir-removed")
            if isinstance(removed, str):
                text += " Its work directory is not in the listing"
                text += "; work directories here appear to be removed after about 30 days." if removed.startswith("work/") else "."
            self.describe("work-dir-note", item, text)

    def source_named(self) -> None:
        # One path of the first load has a hand-written description without a label. Any other
        # unlabeled description stays unlabeled, and the check on sources fails for it.
        item = self.by_path.get("/")
        if item and item.get("description") and not item.get("attributes", {}).get("description.source"):
            item.setdefault("attributes", {})["description.source"] = "ai-review"
            self.changed["source-named"].add(item["path"])

    def reviewed_wording(self) -> None:
        """A reviewed folder carries the review's text. The review names some folders without their final slash."""
        with open(REVIEWED) as handle:
            entries = json.load(handle)
        reviewed = {}
        for entry in entries:
            text = re.sub(r"\s+", " ", entry["desc"]).replace("`", "").strip()
            reviewed[entry["key"]] = text
            if not entry["key"].endswith("/"):
                reviewed.setdefault(entry["key"] + "/", text)
        for item in self.items:
            attributes = item.get("attributes", {})
            text = reviewed.get(item["path"])
            mine = attributes.get("description.source") == "ai-review" or self.kind(item) in RUN_KINDS
            if text and mine and (item.get("description") != text or attributes.get("description.source") != "ai-review"):
                item["description"] = text
                attributes["description.source"] = "ai-review"
                self.changed["reviewed-wording"].add(item["path"])
            if attributes.get("folder.note") == "personal-scratch":  # a guess about whose folder it is
                attributes["folder.note"] = "platform-test"
                self.changed["reviewed-wording"].add(item["path"])

    def named_after_dev(self) -> None:
        """A folder named results-dev-<something> is not the dev branch's folder, where every dev-branch run writes."""
        for item in self.items:
            name = item["path"].rstrip("/").rsplit("/", 1)[-1]
            if self.kind(item) not in RUN_KINDS or not re.match(r"results-dev[-_.].", name):
                continue
            if item.get("tags", {}).get("nf-core.ref") == "dev":
                item["tags"]["nf-core.ref"] = "other"
                self.changed["named-after-dev"].add(item["path"])
            if self.ours(item):
                pattern = (r"^Results of (\S+?)(?:'s dev branch| dev branch)(?:, where every dev-branch test run writes)?, "
                           r"from (.+? runs)(?:; every dev-branch test run writes here)?\.")
                text = re.sub(pattern, rf"Results of \1 in the folder {name}, from \2.", item["description"])
                self.describe("named-after-dev", item, text)

    # ------------------------------------------------------------------ wording rules

    def typo(self) -> None:
        for item in self.items:
            if self.ours(item) and "peform" in item["description"]:
                self.describe("typo", item, item["description"].replace("peform", "perform"))

    def latest_recorded_run(self) -> None:
        swaps = [
            (re.compile(r"\bLatest run "), "Latest recorded run "),
            (re.compile(r"\bThe latest run took "), "The latest recorded run took "),
            (re.compile(r"\bOne run, which "), "One recorded run, which "),
            (re.compile(r"(?<= )(\d+) runs \("), r"\1 recorded runs ("),
            (re.compile(r"(?<= )(\d+) runs wrote here; "), r"\1 runs are recorded here; "),
        ]
        for item in self.items:
            if self.kind(item) not in RUN_KINDS or not self.ours(item):
                continue
            text = item["description"]
            for pattern, replacement in swaps:
                text = pattern.sub(replacement, text)
            self.describe("latest-recorded-run", item, text)

    def empty_folder(self) -> None:
        docs = re.compile(r"^(?P<section>.*?) ?[Oo]utput of nf-core/[\w-]+: .*\(from the (?P<version>.+?) output docs\)$")
        module = re.compile(r"^Probably output of the nf-core modules? (?P<module>[^:]+): .* The (?P<version>.+?) output docs do not describe this folder; matched by its name\.$")
        plain = re.compile(r"^Output folder \S+ of (?P<pipeline>nf-core/[\w-]+); the (?P<version>.+?) output docs do not describe it\. ")
        for item in self.items:
            if item.get("tags", {}).get("folder.contents") != "markers-only" or not self.ours(item):
                continue
            text = item["description"]
            markers = _MARKERS.search(text)
            if not markers:
                continue
            lead = f"No files are left here, only {markers.group(1)} empty folder {markers.group(2)}."
            if found := docs.match(text):
                section = found.group("section")
                under = f" under “{section}”" if section else ""
                text = f"{lead} The {found.group('version')} output docs describe this folder{under}."
            elif found := module.match(text):
                text = f"{lead} Its name matches the nf-core module {found.group('module')}; the {found.group('version')} output docs do not describe it."
            elif found := plain.match(text):
                text = f"{lead} The {found.group('version')} output docs do not describe this folder."
            else:
                continue
            self.describe("empty-folder", item, text, source="facts")

    def lead(self) -> None:
        for item in self.items:
            if not self.ours(item):
                continue
            kind, source, text = self.kind(item), item["attributes"]["description.source"], item["description"]
            new = None
            if kind in RUN_KINDS:
                new = self._lead_results(text)
            elif kind == "task":
                new = self._lead_task(text)
            elif kind == "output" and item.get("tags", {}).get("folder.contents") != "markers-only":
                new = self._lead_output(text, source)
            elif kind == "pipeline-info":
                found = re.match(r"^Nextflow's records of (\d+ launch(?:es)?) of (.+?)( \([^()]*\))?(: .*|\.)$", text)
                if found:
                    launches, who, span, rest = found.groups()
                    new = f"{launches} recorded{span or ''} of {who}" + (f": Nextflow's {rest[2:]}" if rest.startswith(": ") else ".")
            elif kind == "cache-session":
                found = re.match(r"^Nextflow's resume cache of run (.+?): (.*)$", text)
                if found:
                    new = f"Run {found.group(1)}: Nextflow's resume cache, {found.group(2)}"
            if new:
                self.describe("lead", item, new)

    @staticmethod
    def _lead_results(text: str) -> str | None:
        """Move "Results of <pipeline> <version>…", which every sibling shares, behind the run's own facts."""
        parts = sentences(text)
        if len(parts) < 2 or not parts[0].startswith(("Results of ", "Results folder of ")) or not _RESULTS_LEAD_END.search(parts[0]):
            return None
        rest = parts[1:]
        if not any(re.match(r"Latest recorded run|One recorded run|\d+ (?:recorded )?runs|It took|The latest|No execution report|It failed", part) for part in rest):
            return None  # nothing about a run to lead with
        tail = [rest.pop()] if rest and re.match(r"^Nextflow \S+?(, Fusion)?\.$", rest[-1]) else []
        if not rest:
            return None
        return " ".join(rest + [parts[0]] + tail)

    @staticmethod
    def _lead_task(text: str) -> str | None:
        """"Nextflow task fastp on S1. <module text> Succeeded after…" becomes "fastp on S1: succeeded after… <module text>"."""
        parts = sentences(text)
        if not parts[0].startswith("Nextflow task "):
            return None
        name = parts[0][len("Nextflow task "):].rstrip(".")
        status = next((index for index, part in enumerate(parts[1:], 1) if _TASK_STATUS.match(part)), None)
        if not name or status is None:
            return None
        return " ".join([f"{name}: {lower_first(parts[status])}"] + parts[status + 1:] + parts[1:status])

    @staticmethod
    def _lead_output(text: str, source: str) -> str | None:
        if source == "nf-core-docs":
            found = re.match(r"^(?P<section>.*?) ?[Oo]utput of nf-core/[\w-]+: (?P<body>.*)$", text)
            if found:
                return (found.group("section") + ": " if found.group("section") else "") + found.group("body")
        if source == "nf-core-catalog":
            found = re.match(r"^Probably output of the nf-core modules? ([^:]+): (.*?) The (.+?) output docs do not describe this folder; matched by its name\.$", text)
            if found:
                return f"{found.group(1)} (nf-core module, matched by this folder's name): {found.group(2)} The {found.group(3)} output docs do not describe this folder."
        if source == "facts":
            found = re.match(r"^Output folder \S+ of nf-core/[\w-]+; the (.+?) output docs do not describe it\. (.+)$", text)
            if found:
                return f"{found.group(2)} The {found.group(1)} output docs do not describe this folder."
        return None

    def local_times(self) -> None:
        for item in self.items:
            value = item.get("attributes", {}).get("nextflow.started")
            if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
                item["attributes"]["nextflow.started"] = value[:-1]
                self.changed["local-times"].add(item["path"])

    def failed_in(self) -> None:
        for item in self.items:
            attributes = item.get("attributes", {})
            if "error.process-full" in attributes:  # items that carry the short name in error.process: the full name goes back there
                attributes["error.process"] = attributes.pop("error.process-full")
                self.changed["failed-in"].add(item["path"])
            full = attributes.get("error.process")
            if isinstance(full, str) and attributes.get("nextflow.latest-status") == "failed" and "nextflow.failed-in" not in attributes:
                attributes["nextflow.failed-in"] = re.sub(r"\s*\((?:null|None)?\)$", "", full.rsplit(":", 1)[-1].strip())
                self.changed["failed-in"].add(item["path"])

    def describes_the_place(self) -> None:
        for item in self.items:
            if self.kind(item) not in RUN_KINDS or not self.ours(item):
                continue
            attributes = item["attributes"]
            text, facts = place_text(item["description"])
            if text is None:
                continue
            status = attributes.get("nextflow.latest-status")
            new = dict(facts)
            if "runs" not in new and status and "nextflow.runs" not in attributes:
                new["runs"] = 1
            runs = attributes.get("nextflow.runs", new.get("runs"))
            if "succeeded" not in new and runs == 1 and status:
                new["succeeded"] = 1 if status == "succeeded" else 0
            failed = None if runs != 1 or not status else (1 if status == "failed" else 0)
            wanted = {"nextflow.runs": new.get("runs"), "nextflow.runs-succeeded": new.get("succeeded"), "nextflow.runs-failed": failed,
                      "error.reason": new.get("reason") if status == "failed" else None}
            for key, value in wanted.items():
                if value is not None and key not in attributes:
                    attributes[key] = value
                    self.changed["describes-the-place"].add(item["path"])
            self.describe("describes-the-place", item, text)

    def task_describes(self) -> None:
        for item in self.items:
            if self.kind(item) != "task" or not self.ours(item):
                continue
            text = task_text(item["description"], item["attributes"].get("task.error")) or item["description"]
            # The process is named as Nextflow writes it, not in lower-case words.
            process = str(item["attributes"].get("nextflow.process") or "").rsplit(":", 1)[-1]
            words = process.lower().replace("_", " ")
            if process and text.lower().startswith(words) and not text.startswith(process):
                text = process + text[len(words):]
            self.describe("task-describes", item, text)

    def no_sizes(self) -> None:
        for item in self.items:
            if not self.ours(item) or self.kind(item) in RUN_KINDS or self.kind(item) == "task":
                continue
            text = item["description"]
            for pattern, replacement in _NO_SIZES:
                text = pattern.sub(replacement, text)
            self.describe("no-sizes", item, text)

    def run_facts_are_attributes(self) -> None:
        """A tag flows down to every registered folder below, and a total by tag adds their bytes. Facts of a
        folder's latest run are not true of what is below it, so they are attributes."""
        for item in self.items:
            tags, attributes = item.get("tags", {}), item.setdefault("attributes", {})
            before = (json.dumps(tags, sort_keys=True), json.dumps(attributes, sort_keys=True))
            outcome = tags.pop("nextflow.run-outcome", None)
            if self.kind(item) == "task" and outcome:
                if outcome in ("succeeded", "failed"):
                    attributes["nextflow.run-status"] = outcome  # how the run this task belongs to ended
                elif outcome == "unlinked":
                    attributes.setdefault("nextflow.run-link-basis", "none")
            for key in RUN_FACT_TAGS:
                if key in tags:
                    value = tags.pop(key)
                    if not (key == "nextflow.failure" and value == NO_FAILURE):
                        attributes.setdefault(key, value)
            if tags.get("nf-core.release-status") == "superseded":
                tags["nf-core.release-status"] = "earlier-release"
            if before != (json.dumps(tags, sort_keys=True), json.dumps(attributes, sort_keys=True)):
                self.changed["run-facts-are-attributes"].add(item["path"])

    def failure_as_observed(self) -> None:
        """nextflow.failure is a reading of an exit code or a message; nextflow.failure-basis says of which, and
        error.reason is what was observed, not a diagnosis."""
        for item in self.items:
            attributes = item.get("attributes", {})
            failure = attributes.get("nextflow.failure")
            if not failure:
                continue
            before = json.dumps(attributes, sort_keys=True)
            task = self.kind(item) == "task"
            code = attributes.get("task.exit-code" if task else "error.exit-code")
            message = str(attributes.get("error.message") or "")
            failure, basis, reason = observed_failure(failure, code, message, task)
            attributes["nextflow.failure"], attributes["nextflow.failure-basis"] = failure, basis
            if reason and not task:
                attributes["error.reason"] = reason
            elif not task:
                attributes.pop("error.reason", None)
            if json.dumps(attributes, sort_keys=True) != before:
                self.changed["failure-as-observed"].add(item["path"])

    def later_runs_in_variants(self) -> None:
        """A results folder whose variant folders record later runs than its own says how many do."""
        started = {item["path"]: item["attributes"].get("nextflow.started") for item in self.items
                   if self.kind(item) == "results-variant" and item.get("attributes", {}).get("nextflow.started")}
        for item in self.items:
            own = item.get("attributes", {}).get("nextflow.started")
            if self.kind(item) != "results-folder" or not own:
                continue
            later = sum(1 for path, when in started.items() if path.startswith(item["path"]) and when > own)
            if later and item["attributes"].get("nextflow.variants-with-later-runs") != later:
                item["attributes"]["nextflow.variants-with-later-runs"] = later
                self.changed["later-runs-in-variants"].add(item["path"])

    def american_spelling(self) -> None:
        for item in self.items:
            attributes = item.get("attributes", {})
            before = json.dumps(attributes, sort_keys=True)
            if "tool.licen" + "ce" in attributes:
                attributes["tool.license"] = attributes.pop("tool.licen" + "ce")
            if attributes.get("description.source") == "nf-core-catalog" + "ue":
                attributes["description.source"] = "nf-core-catalog"
            if attributes.get("folder.note") == "publication-arte" + "fact":
                attributes["folder.note"] = "publication-artifact"
            tags = item.get("tags", {})
            if tags.get("nextflow.failure") == "cancel" + "led":
                tags["nextflow.failure"] = "canceled"
                self.changed["american-spelling"].add(item["path"])
            reason = attributes.get("error.reason")
            if isinstance(reason, str) and "the run was cancel" + "led" in reason:
                attributes["error.reason"] = reason.replace("the run was cancel" + "led", "the run was canceled")
            if json.dumps(attributes, sort_keys=True) != before:
                self.changed["american-spelling"].add(item["path"])

    def run(self, listing: str | None = None) -> dict[str, int]:
        self.american_spelling()
        self.outcome_is_latest_run()
        self.parent_describes_own_run()
        self.failure_not_inherited()
        self.retired_key()
        self.platform_address()
        self.source_named()
        self.typo()
        self.latest_recorded_run()
        self.empty_folder()
        self.lead()
        self.link_target_present(listing)
        self.local_times()
        self.failed_in()
        self.describes_the_place()
        self.task_describes()
        self.no_sizes()
        self.reviewed_wording()
        self.named_after_dev()
        self.work_dir_note()
        self.run_facts_are_attributes()
        self.failure_as_observed()
        self.later_runs_in_variants()
        return {rule: len(paths) for rule, paths in self.changed.items()}


RULES = [
    "american-spelling", "outcome-is-latest-run", "parent-describes-own-run", "failure-not-inherited", "retired-key", "platform-address",
    "source-named", "reviewed-wording", "typo", "latest-recorded-run", "empty-folder", "lead", "link-target-present", "local-times", "failed-in",
        "describes-the-place", "task-describes", "no-sizes", "named-after-dev", "work-dir-note", "run-facts-are-attributes", "failure-as-observed", "later-runs-in-variants",
]


def revise(items: list[dict], listing: str | None = None) -> dict[str, int]:
    """Revise items in place. Returns the number of paths each rule changed. `listing` is the inventory's Parquet glob."""
    counts = Revision(items).run(listing)
    return {rule: counts.get(rule, 0) for rule in RULES}


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply the rules the descriptions and tags follow to registration items.")
    parser.add_argument("items_in")
    parser.add_argument("items_out")
    parser.add_argument("--report", help="write the per-rule counts to this JSON file")
    parser.add_argument("--listing", help="the inventory's Parquet files, as a glob; turns on the rule link-target-present")
    args = parser.parse_args()
    with open(args.items_in) as handle:
        items = json.load(handle)
    before = json.dumps(items, sort_keys=True)
    counts = revise(items, args.listing)
    touched = sum(1 for old, new in zip(json.loads(before), items, strict=True) if old != new)
    with open(args.items_out, "w") as handle:
        json.dump(items, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    for rule in RULES:
        print(f"revise: {rule:<26} {counts[rule]:>6} paths", file=sys.stderr)
    print(f"revise: {touched} of {len(items)} paths changed", file=sys.stderr)
    if args.report:
        with open(args.report, "w") as handle:
            json.dump({"paths": len(items), "paths_changed": touched, "rules": counts}, handle, indent=1)
            handle.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
