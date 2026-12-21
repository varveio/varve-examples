#!/usr/bin/env python3
"""The showcase's stages, in order. This file is the one place that knows the order.

    pipeline.py STAGE [STAGE...] --work WORK [options]

Stages (run the ones named, in the order given):

  list       List the whole bucket into --base-home. BILLS THE BUCKET'S OWNERS. Needs --bill-the-owners.
  plan       Print what `fetch` would ask the bucket for. Reads the listing and the saved catalog; no request to anyone.
  fetch      Download nf-co.re's catalog and output docs pages (kept), read the run and task files
             from the bucket, each byte range once, then build the items.
             BILLS THE BUCKET'S OWNERS. Needs --bill-the-owners.
  items      catalog, harvest and build from the files already fetched. No request to anyone.
  revise     Apply the rules of revise.py to --items, into WORK/items.json.
  home       Start WORK/home afresh as a copy of --base-home.
  analyze    Store the totals of WORK/home's listing in use (Varve 0.4 on), which grouped sizes need.
  load       Load WORK/items.json into WORK/home (--dry-run changes nothing).
  check      Check WORK/home; any failed check stops the run.
  export     Export WORK/home to WORK/export.json.
  compare    Compare --reference with WORK/export.json, explaining the revisions.
  manifest   Write WORK/inputs-manifest.tsv: every input with its size and SHA-256.
  pack       Compact and pack WORK/home into WORK/pack/NAME.tar.gz with a manifest.
  taxonomy   Write docs/taxonomy.md from WORK/items.json.
  record     revise, home, analyze, load, check.
  update     Bring WORK/home up to a new listing: list (needs --bill-the-owners unless the home
             already holds a newer listing), compare the two listings, fetch only new or changed
             run files, rebuild, and write only the paths the bucket changed. --dry-run prints
             what changed and what would be fetched, and stops before fetching or writing.

`items` has three steps, each a folder of this package:
  catalog/  nf-co.re's pipelines, modules and output docs, joined to the listing
  harvest/    the bucket's run and task files: what to fetch, the fetcher, the parsers
  items/      one registration item per path

Every script that reads a downloaded file runs with `python -I`, and none executes what it reads.
The record stages run varve with the cloud out of reach (record.py).
"""
from __future__ import annotations

import argparse
import datetime as dt
import glob
import os
import shutil
import subprocess
import sys
import urllib.request

PACKAGE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.dirname(PACKAGE)
DATA = os.path.join(EXAMPLE, "data")
BUCKET = "s3://nf-core-awsmegatests"

#: The most each fetch round may ask for: about a tenth over what a full fetch of this bucket takes.
LIMITS = {
    "round1": (132_000, 1_600_000_000),
    "round1-cache-sample": (100, 1_000_000),
    "round1-cache-session": (400, 2_000_000),
    "round1-multiqc-heads": (300, 3_000_000),
    "round2": (56_000, 170_000_000),
    "round3-headers": (900, 95_000_000),
}

CATALOG_STEPS = ["listing_tables", "releases", "release_folders", "docs_versions", "docs_fetch", "modules", "file_kinds"]


def say(message: str) -> None:
    print(f"== {message}", file=sys.stderr, flush=True)


class Pipeline:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.work = os.path.abspath(args.work)
        self.python = args.python
        self.catalog_dir = os.path.join(self.work, "catalog")
        self.harvest_dir = os.path.join(self.work, "harvest")
        self.database = os.path.join(self.harvest_dir, "meta.duckdb")
        self.raw = os.path.join(self.harvest_dir, "raw")
        self.home = os.path.join(self.work, "home")
        self.changed: str | None = None  # in an update: the file of keys the two listings differ on
        self.env = dict(os.environ, SHOWCASE_CATALOG=self.catalog_dir, VARVE_META_DB=self.database,
                        SHOWCASE_LISTED_KEYS=os.path.join(self.harvest_dir, "listed-keys.txt"))

    # ------------------------------------------------------------------ running things

    def script(self, relative: str, *arguments: str, isolated: bool = False, log: str | None = None, cwd: str | None = None) -> None:
        """Run one script of the package. With `log`, its standard output goes to that file."""
        command = [self.python] + (["-I"] if isolated else []) + [os.path.join(PACKAGE, relative), *arguments]
        if log:
            with open(log, "w") as out:
                subprocess.run(command, check=True, stdout=out, env=self.env, cwd=cwd)
        else:
            subprocess.run(command, check=True, env=self.env, cwd=cwd)

    def fetch(self, jobs: str, raw: str, threads: int, label: str, plan_only: bool = False) -> None:
        requests, size = LIMITS[label]
        # The plan gains each key's ETag in the listing: a cached copy is reused only if it is of that object.
        with_etags = os.path.join(self.harvest_dir, f"jobs-{label}.tsv")
        self.script("harvest/plan_etags.py", self.database, jobs, with_etags)
        self.script("harvest/fetch.py", with_etags, raw, str(threads), "--label", label, "--max-requests", str(requests), "--max-bytes", str(size),
                    *(["--changed", self.changed] if self.changed else []), *(["--plan"] if plan_only else []), isolated=True)

    def need_consent(self, stage: str) -> None:
        if not self.args.bill_the_owners:
            sys.exit(f"pipeline: `{stage}` reads the bucket and bills its owners. A saved listing and working folder avoid it. "
                     "To go ahead, pass --bill-the-owners.")

    def listing(self) -> str:
        found = self.args.listing or next(iter(sorted(glob.glob(os.path.join(self.args.base_home, "inventories", "*", "*", "data")))), None)
        if not found or not os.path.isdir(found):
            sys.exit("pipeline: no listing: pass --listing, or --base-home with an inventory in it")
        return os.path.abspath(found)

    # ------------------------------------------------------------------ the bucket

    def stage_list(self) -> None:
        self.need_consent("list")
        varve = os.environ.get("VARVE_BIN", "varve")
        env = dict(os.environ, VARVE_HOME=os.path.abspath(self.args.base_home))
        for command in (["storage", "add", BUCKET, "--s3-region", "eu-west-1", "--anonymous", "--slug", "megatests"],
                        ["inventory", "create", "megatests"],
                        ["storage", "edit", "megatests", "--no-live-listing"]):
            subprocess.run([varve, *command], check=True, env=env)

    def stage_plan(self) -> None:
        self.items(mode="plan")

    def stage_fetch(self) -> None:
        self.need_consent("fetch")
        self.items(mode="fetch")

    def stage_items(self) -> None:
        self.items(mode="cached")

    # ------------------------------------------------------------------ listing to items

    def items(self, mode: str) -> None:
        for folder in ("ext", "catalog", "harvest", "build"):
            os.makedirs(os.path.join(self.work, folder), exist_ok=True)
        link = os.path.join(self.work, "listing")
        if os.path.islink(link):
            os.remove(link)
        os.symlink(self.listing(), link)
        self.catalog(online=mode == "fetch")
        if not self.harvest(mode):
            return
        self.joins()
        self.build(mode)

    def catalog(self, online: bool) -> None:
        """Join nf-co.re's catalog to the listing. Only `fetch` and `update --bill-the-owners` download from nf-co.re;
        every other stage reads WORK/ext and WORK/catalog/cache and stops if the two catalog files are missing."""
        say("catalog: nf-co.re's pipelines and modules, releases, output docs, file kinds")
        for name in ("pipelines.json", "components.json"):
            target = os.path.join(self.work, "ext", name)
            if os.path.exists(target) and os.path.getsize(target):
                continue
            if not online:
                sys.exit(f"pipeline: {target} is missing. This stage makes no request: `fetch` downloads nf-co.re's catalog, or copy a saved WORK/ext.")
            urllib.request.urlretrieve(f"https://nf-co.re/{name}", target)
        shutil.copy(os.path.join(DATA, "edam-format-labels.csv"), self.catalog_dir)
        for step in CATALOG_STEPS:
            if step == "docs_fetch" and not online:
                continue  # output docs pages not in the cache are done without
            self.script(f"catalog/{step}.py", log=os.path.join(self.catalog_dir, f"{step}.log"), cwd=self.catalog_dir)
        self.script("catalog/docs_sections.py", isolated=True, log=os.path.join(self.catalog_dir, "docs_sections.log"), cwd=self.catalog_dir)

    def harvest(self, mode: str) -> bool:
        """Plan, fetch if asked, and parse. Returns False when only a plan was wanted."""
        H = self.harvest_dir
        say("harvest: metadata files in the listing, and the fetch plan")
        self.script("harvest/metadata_files.py", self.database, os.path.join(self.work, "listing", "*.parquet"), log=os.path.join(H, "metadata_files.log"))
        self.script("harvest/fetch_plan.py", self.database, os.path.join(H, "fetch-plan.tsv"), log=os.path.join(H, "fetch_plan.log"))
        if mode in ("plan", "fetch"):
            self.fetch(os.path.join(H, "fetch-plan.tsv"), self.raw, 16, "round1", plan_only=True)
        if mode == "plan":
            print("plan only: rounds 2 and 3 are planned from round 1's files (45,780 and about 800 requests in December 2026)", file=sys.stderr)
            return False
        if mode == "fetch":
            self.fetch(os.path.join(H, "fetch-plan.tsv"), self.raw, 16, "round1")
            self.fetch(os.path.join(DATA, "fetch-list-cache-sample.tsv"), self.raw, 4, "round1-cache-sample")
            self.fetch(os.path.join(DATA, "fetch-list-cache-session.tsv"), self.raw, 4, "round1-cache-session")
            self.fetch(os.path.join(DATA, "fetch-list-multiqc-heads.tsv"), os.path.join(H, "raw_head"), 4, "round1-multiqc-heads")
        if not os.path.exists(os.path.join(self.raw, "index.tsv")):
            sys.exit(f"pipeline: no fetched files in {self.raw}: restore a saved working folder, or run `fetch` (it bills the bucket's owners)")

        say("harvest: parse runs and tasks")
        self.listed_keys()
        self.parse_tasks(first=True)
        if mode == "fetch":
            self.script("harvest/fetch_plan_tasks.py", self.database, os.path.join(H, "fetch-plan-tasks.tsv"))
            self.fetch(os.path.join(H, "fetch-plan-tasks.tsv"), self.raw, 16, "round2")
            self.listed_keys()
            self.parse_tasks(first=False)
        self.script("harvest/task_details.py", self.database, isolated=True, log=os.path.join(H, "task_details.log"))
        return True

    def listed_keys(self) -> None:
        """Say what this build's listing names under each cached key; the parsers read nothing else.
        The step stops the build when a cached object is of another size or ETag than the listing's."""
        H = self.harvest_dir
        self.script("harvest/listed_keys.py", self.database, os.path.join(H, "listed-keys.txt"), self.raw, os.path.join(H, "raw_head"),
                    *(["--changed", self.changed] if self.changed else []))

    def parse_tasks(self, first: bool) -> None:
        H = self.harvest_dir
        if first:
            self.script("harvest/run_files.py", self.raw, self.database, isolated=True, log=os.path.join(H, "run_files.log"))
        self.script("harvest/task_files.py", self.raw, self.database, isolated=True, log=os.path.join(H, "task_files.log"))
        self.script("harvest/run_task_tables.py", self.database, log=os.path.join(H, "run_task_tables.log"))

    def joins(self) -> None:
        say("joins: tasks to modules, output docs to folders")
        C, H = self.catalog_dir, self.harvest_dir
        self.script("catalog/task_modules.py", log=os.path.join(C, "task_modules.log"), cwd=C)
        self.script("catalog/release_details.py", log=os.path.join(C, "release_details.log"), cwd=C)
        self.script("catalog/module_summaries.py", log=os.path.join(C, "summaries.md"), cwd=C)  # also writes module_map, which the next step reads
        self.script("catalog/docs_matching.py", log=os.path.join(C, "docs_matching.log"), cwd=C)
        self.script("harvest/statistics_report.py", self.database, log=os.path.join(H, "stats.md"))
        self.script("harvest/coverage_report.py", self.database, isolated=True, log=os.path.join(H, "catalog.md"))

    def build(self, mode: str) -> None:
        say("items: one registration item per path")
        H, out = self.harvest_dir, os.path.join(self.work, "build", "out")
        self.script("items/report_errors.py", self.raw, os.path.join(self.work, "build", "errors.tsv"), isolated=True)
        self.script("items/build_items.py", self.work, out, isolated=True)
        # File headers: the output folders come from the build above, so fetch, parse and build again.
        if mode == "fetch":
            plan = os.path.join(H, "fetch-plan-headers.tsv")
            self.script("harvest/file_headers.py", "jobs", self.database, os.path.join(out, "items.json"), plan, isolated=True)
            self.fetch(plan, self.raw, 8, "round3-headers")
            self.listed_keys()
        with open(os.path.join(self.raw, "index.tsv")) as index:
            have_headers = any(line.startswith("header_") for line in index)
        if have_headers:
            self.script("harvest/file_headers.py", "parse", self.raw, self.database, isolated=True, log=os.path.join(H, "file_headers.log"))
            self.script("items/build_items.py", self.work, out, isolated=True)
        print(f"items: {os.path.join(out, 'items.json')}", file=sys.stderr)

    # ------------------------------------------------------------------ items to a packed record

    def stage_revise(self) -> None:
        os.makedirs(self.work, exist_ok=True)
        source = self.args.items or os.path.join(self.work, "build", "out", "items.json")
        import listing_folders
        listing = os.path.join(self.args.listing, "*.parquet") if self.args.listing else listing_folders.inventory_parquet(self.args.base_home)
        self.script("revise.py", source, os.path.join(self.work, "items.json"), "--report", os.path.join(self.work, "revise-report.json"),
                    *(["--listing", listing] if listing else []))

    def stage_home(self) -> None:
        shutil.rmtree(self.home, ignore_errors=True)
        state = os.path.join(self.work, "loaded.json")
        if os.path.exists(state):
            os.remove(state)
        shutil.copytree(self.args.base_home, self.home)
        self.script("compact.py", self.home)

    def stage_analyze(self) -> None:
        """Store the totals of the inventory in use (Varve 0.4 on), which grouped sizes and the hosted server read.

        Without them Varve 0.4 sizes no group, and the saved views' answers could not be written. Varve 0.3
        has no such command and needs none; a record with no inventory has nothing to analyze.
        """
        import record as rec

        record = rec.Record(self.home)
        wanted = rec.settings()["storage"]
        # By its URI, as load.py finds it: a base home may name the bucket otherwise until load renames it.
        storage = next((found for found in record.storages() if found.get("uri") == wanted["uri"]), None)
        if not (storage or {}).get("inventory_id"):
            say(f"analyze: {wanted['uri']} has no inventory in use; nothing to store")
            return
        if record.run("inventory", "analyze", "--help", check=False).returncode != 0:
            say("analyze: this Varve has no `inventory analyze`; nothing to store")
            return
        say(f"analyze: storing the totals of {storage['inventory_id']}")
        record.run("inventory", "analyze", storage["slug"])

    def stage_load(self) -> None:
        state = os.path.join(self.work, "loaded.json")
        extra = ["--previous", state] if os.path.exists(state) else []
        extra += ["--dry-run"] if self.args.dry_run else ["--state", state]
        self.script("load.py", self.home, os.path.join(self.work, "items.json"), *extra)

    def stage_check(self) -> None:
        self.script("check.py", self.home, *(["--no-expect"] if self.args.no_expect else []))

    # ------------------------------------------------------------------ update

    def inventories(self) -> tuple[str | None, str | None, str | None]:
        """The Parquet folders of the listing in use and of the one before it, and the listing in use's time."""
        import record as rec

        storage = rec.Record(self.home).storage("megatests")
        in_use = (storage or {}).get("inventory_id")
        folders = sorted(glob.glob(os.path.join(self.home, "inventories", "*", "inv_*", "data")))
        current = next((folder for folder in folders if os.path.basename(os.path.dirname(folder)) == in_use), None)
        others = [folder for folder in folders if folder != current]
        return current, (others[-1] if others else None), ((storage or {}).get("inventory_use") or {}).get("published_at")

    def stage_update(self) -> None:
        state = os.path.join(self.work, "loaded.json")
        if not os.path.exists(state) or not os.path.isdir(self.home):
            sys.exit("pipeline: update needs WORK/home and WORK/loaded.json, which `load` leaves")
        new, old, listed = self.inventories()
        if self.args.old_listing:
            old = os.path.abspath(self.args.old_listing)
        if old is None:
            if self.args.dry_run or not self.args.bill_the_owners:
                sys.exit("pipeline: the home holds one listing. A new one is about 6,700 list requests ($0.03) on the bucket's owners: "
                         "run update with --bill-the-owners to take it. A dry run never lists.")
            say("update: a new listing of the bucket (anonymous; the record keeps the old one)")
            env = {name: value for name, value in os.environ.items() if not name.startswith("AWS_") and name.upper() not in ("HTTP_PROXY", "HTTPS_PROXY")}
            env.update(VARVE_HOME=self.home, AWS_EC2_METADATA_DISABLED="true", AWS_SHARED_CREDENTIALS_FILE=os.devnull, AWS_CONFIG_FILE=os.devnull)
            subprocess.run([os.environ.get("VARVE_BIN", "varve"), "inventory", "create", "megatests"], check=True, env=env)
            new, old, listed = self.inventories()
        folder = os.path.join(self.work, "update")
        os.makedirs(folder, exist_ok=True)
        diff = os.path.join(folder, "diff.json")

        say("update: what changed between the two listings")
        self.changed = os.path.join(folder, "changed-keys.txt")
        self.script("listing_diff.py", os.path.join(old, "*.parquet"), os.path.join(new, "*.parquet"), "--json", diff, "--changed-keys", self.changed)
        self.args.listing = new
        if self.args.dry_run:
            self.items(mode="plan")
            print("dry run: nothing was fetched and the record was not changed", file=sys.stderr)
            return
        if not self.args.bill_the_owners:
            print("update: without --bill-the-owners nothing is fetched; new runs are described only from files already in the cache", file=sys.stderr)
        self.items(mode="fetch" if self.args.bill_the_owners else "cached")

        say("update: merge, revise, and write only what changed")
        merged = os.path.join(folder, "items-merged.json")
        self.script("update.py", state, os.path.join(self.work, "build", "out", "items.json"), diff, os.path.join(new, "*.parquet"), merged,
                    "--as-of", (listed or "")[:10], "--report", os.path.join(folder, "merge-report.json"))
        self.script("revise.py", merged, os.path.join(self.work, "items.json"), "--report", os.path.join(self.work, "revise-report.json"),
                    "--listing", os.path.join(new, "*.parquet"))
        self.stage_analyze()  # the new listing in use has no stored totals until it is analyzed
        self.script("load.py", self.home, os.path.join(self.work, "items.json"), "--previous", state, "--only-changed", "--state", state)
        self.args.no_expect = True
        self.stage_check()

    def stage_export(self) -> None:
        self.script("record.py", self.home, os.path.join(self.work, "export.json"))

    def stage_compare(self) -> None:
        if not self.args.reference:
            sys.exit("pipeline: compare needs --reference, an export of the record to compare with")
        self.stage_export()
        current, _, _ = self.inventories()
        listing = os.path.join(current, "*.parquet") if current else None
        self.script("compare.py", self.args.reference, os.path.join(self.work, "export.json"), "--revised", *(["--listing", listing] if listing else []))

    def stage_manifest(self) -> None:
        self.script("input_manifest.py", self.work, os.path.join(self.work, "inputs-manifest.tsv"), "--summary", os.path.join(self.work, "inputs-summary.json"))

    def stage_pack(self) -> None:
        """Check the home, then pack a copy of it that holds only the listing in use."""
        import record as rec

        self.stage_check()
        staging = os.path.join(self.work, "pack-home")
        shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(self.home, staging, ignore=shutil.ignore_patterns("*-wal", "*-shm", "*.lock", "*.log", "*.owner", "*.supervisor"))
        record = rec.Record(staging)
        in_use = (record.storage("megatests") or {}).get("inventory_id")
        for inventory in record.json("inventory", "list", "megatests").get("items", []):
            if inventory.get("id") != in_use:
                record.run("inventory", "remove", inventory["id"])  # an update keeps the listing before; a server needs only the one in use
        self.script("compact.py", staging)
        name = self.args.name or f"nf-core-{dt.datetime.now(dt.timezone.utc):%Y-%m-%d}"
        self.script("pack.py", staging, os.path.join(self.work, "pack"), "--name", name, "--revisions", os.path.join(self.work, "revise-report.json"),
                    "--inputs", self.args.inputs or os.path.join(DATA, "input-checksums.json"))
        shutil.rmtree(staging, ignore_errors=True)

    def stage_taxonomy(self) -> None:
        self.script("items/taxonomy.py", os.path.join(self.work, "items.json"), isolated=True, log=os.path.join(EXAMPLE, "docs", "taxonomy.md"))

    def stage_record(self) -> None:
        for stage in ("revise", "home", "analyze", "load", "check"):
            getattr(self, f"stage_{stage}")()


STAGES = ["list", "plan", "fetch", "items", "revise", "home", "analyze", "load", "check", "export", "compare", "manifest", "pack", "taxonomy", "record", "update"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run stages of the nf-core megatests showcase.", epilog=__doc__.split("\n\n", 2)[2],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stages", nargs="+", choices=STAGES, metavar="STAGE")
    parser.add_argument("--work", default="work", help="working folder for every stage's output (default: work)")
    parser.add_argument("--base-home", default=None, help="a Varve home with the bucket and its inventory and no registered paths (default: WORK/listing-home)")
    parser.add_argument("--listing", help="the inventory's Parquet folder (default: found in --base-home)")
    parser.add_argument("--items", help="the items to revise (default: WORK/build/out/items.json)")
    parser.add_argument("--reference", help="an export of the record to compare with")
    parser.add_argument("--name", help="the pack's name (default: nf-core-<today>)")
    parser.add_argument("--inputs", help="the input checksums the pack's manifest records (default: data/input-checksums.json)")
    parser.add_argument("--dry-run", action="store_true", help="with load: change nothing. With update: print the changes and the fetch plan, and stop")
    parser.add_argument("--old-listing", help="with update: the Parquet folder of the listing to compare with (default: the home's previous one)")
    parser.add_argument("--no-expect", action="store_true", help="with check and pack: the record is of a newer listing than the settings file's counts")
    parser.add_argument("--bill-the-owners", action="store_true", help="allow `list` and `fetch`, whose requests the bucket's owners pay for")
    parser.add_argument("--python", default=sys.executable, help="the Python that runs the stages (default: this one)")
    args = parser.parse_args()
    args.base_home = args.base_home or os.path.join(args.work, "listing-home")
    pipeline = Pipeline(args)
    import record as rec

    try:
        for stage in args.stages:
            getattr(pipeline, f"stage_{stage}")()
    except subprocess.CalledProcessError as failure:
        print(f"pipeline: stage `{stage}` stopped: a step exited {failure.returncode}", file=sys.stderr)
        return failure.returncode or 1
    except rec.VarveError as failure:
        print(f"pipeline: stage `{stage}` stopped: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
