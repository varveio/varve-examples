# The build behind the hosted demo: nf-core megatests

**A worked case, not a template.** This is the build of one record for one public bucket, with
its layout, its limits and its hosting rules written in. To use Varve on your own Nextflow
bucket, go to [`nextflow/`](../../nextflow/); nothing there depends on this folder.

The build behind the [hosted demo](https://demo.varve.io/nf-core/): a Varve record of
`s3://nf-core-awsmegatests`, the public bucket where [nf-core](https://nf-co.re) keeps the
output of its pipelines' full-size tests. The record is of the listing of 9 December 2026:
5,052,602 files, 59 TiB, **38,951 registered paths**. Each path has a description that says
what the path is, tags, and attributes that carry the facts of its runs; each description says
where its words come from.

This repository has three layers. [`nextflow/`](../../nextflow/) works for any Nextflow
pipeline; its `--nf-core` flag adds what applies to nf-core pipelines on anyone's data; this
folder is only what is specific to this one bucket and to hosting its record.

## What the record joins

| Source | What it gives | Read how |
|---|---|---|
| The bucket's listing | every object's key, size, date and storage class; from them, each folder's size and file count | one listing by Varve (Swath), kept as an inventory |
| nf-co.re's catalog | each pipeline's releases and their commits, 2,190 modules with their tools, and each release's output documentation | `pipelines.json`, `components.json` and one docs page per release, from nf-co.re |
| The runs' own files | run name, outcome, duration, CPU hours, work directory, the failing process and message, software versions, parameters (five allow-listed values) | the small files in `pipeline_info/`, once each |
| Each task's own files | process, sample, container, command, exit code, runtime, peak memory, upstream tasks | `.command.*`, `.exitcode` and Nextflow's cloud-cache records, once each |
| Data file headers | reference genome, samples, the programs that made the file | the first 128 KB of one BAM or CRAM and the first 64 KB of one VCF per output folder |

What a folder looks like afterwards, from `varve show` on the record (trimmed):

```
Path:           megatests:rnasplice/results-dev/
Description:    Results of nf-core/rnasplice's dev branch, from full-size test runs; every
                dev-branch test run writes here.
Tags:           area=results  folder.kind=results-folder  nf-core.pipeline=rnasplice  nf-core.ref=dev …
Attributes:     nextflow.latest-status=failed
                nextflow.failed-in=LEAFCUTTER_DIFFERENTIALSPLICING (GS689-PC3E)
                nextflow.failure=container-exit   nextflow.failure-basis=message-pattern
                error.reason=container exited with code 1: Essential container in task exited
                nextflow.run-name=stoic_kirch
                nextflow.started=2026-12-09T14:40:57
                nextflow.duration-s=6516
                nextflow.cpu-hours=119.9
                nextflow.runs=5   nextflow.runs-failed=3   nextflow.runs-succeeded=2
                nextflow.work-dir=work/rnasplice/work-dev/
                error.task-dir=work/rnasplice/work-dev/fd/416c75079a1e4cb733b71f044b818d/
                …
Files:          67,450
Size:           99.0 GiB
```

The description says what the folder is and stays true next week. How its latest recorded run
went is in the attributes, which the page shows as a line of facts under the title (the keys in
`ui.header-attributes`). Both links resolve: the work directory, and the failing task's folder,
whose own record has the task's command, exit code, peak memory and error line
(`TypeError: can only concatenate str (not "int") to str`). `varve summary` finds 15 layouts
that hold 66,370 of the folder's 67,450 files. A folder whose work directory is not in the listing
carries `nextflow.work-dir-removed` instead, as plain text; work directories under `work/` appear
to be removed after about 30 days.

Every fact of a run is an attribute. A tag flows down to every registered folder below and a
total by tag adds their bytes, so a tag `failed` on a results folder would count all its output
folders as failed. The tags are what is true of a folder and everything under it: the pipeline,
the area, the kind of folder and of data, the tool.

[`docs/taxonomy.md`](docs/taxonomy.md) lists every folder kind, tag key and attribute key in
the record with counts, examples and the source of each. The naming conventions the UI relies on
are in [`nextflow/docs/conventions.md`](../../nextflow/docs/conventions.md).

## Stages

```
 listing ─► catalog ─► harvest ─► joins ─► build ─► revise ─► load ─► check ─► pack
 (bucket)   (nf-co.re)   (bucket)                     items     record            archive
```

`megatests/pipeline.py` owns the stages and their order; `make STAGE` is shorthand for it
(`make help`). Each stage has stated inputs and outputs and prints a line of counts.
Only `listing` and `harvest` read the bucket, and only when told to. [docs/stages.md](docs/stages.md)
describes every stage and script; [docs/runbook.md](docs/runbook.md) is the maintainers' runbook.

## What you can run, and what only a maintainer can

**Anyone, with nothing but this repository:** the tests. They build a made-up record end to end
(revise, load, check, compare, pack), run the fetcher against a local server, and run the update
on two made-up listings.

```sh
pip install --require-hashes -r requirements.txt
VARVE_BIN=$(command -v varve) make lint test
```

**A maintainer, with saved inputs:** the record itself. Rebuilding it reads nothing from the
bucket, but it needs inputs that are not in this repository and are not published:

- a **base home**: a Varve home with the bucket and its inventory, and no registered paths
  (about 115 MB of Parquet);
- the **items** the record is loaded from (47 MB of JSON, exported with `megatests/record.py`), or
  a working folder with a **raw cache** of fetched files (1.6 GB; it holds the bucket's params
  files as they are and must stay private).

`data/input-checksums.json` has the checksums of the listing and the items, so a copy can be
checked. Whether these inputs will be published is not decided.

```sh
export VARVE_BIN=/path/to/varve            # v0.3.0 or v0.4.0, the release the server runs

make record  WORK=work ITEMS=items.json BASE_HOME=base-home   # revise, analyze, load, check: about 6 minutes
make compare WORK=work REFERENCE=reference.json               # against an export of the served record
make pack    WORK=work NAME=nf-core-2026-12-09-main-fa5263d-7 # the archive and its manifest
```

**Which Varve.** The record and its saved views need the query language, so the build needs
v0.3.0 or a later release that `pack` knows (`SCHEMA_VERSIONS` in `megatests/pack.py`): the
pack must be made with the release the server runs, since a server refuses a record at another
schema. CI runs the tests with v0.3.0. A record written with an earlier release is upgraded in
place by the first command of a later one that opens it, and earlier releases refuse it
afterwards; the stages from `home` on open only their copy of the base home, `WORK/home`.
From v0.4.0, `record` and `update` also run `analyze` before `load`: it stores the totals of the
listing in use (`varve inventory analyze`), from which v0.4 sizes a group and the hosted server
answers. Without them a group's size is unknown, and `load` refuses to write a saved view's
answer rather than write 0 B. The pack behind the demo was made with a build of
`main` at `fa5263d`, shortly before v0.2.0, which is why its name carries the commit; it has not
been rebuilt or checked with v0.3.0.

Every stage from `revise` on runs `varve` with no credentials and a proxy that refuses every
connection, and the record it writes has live listing turned off, so neither the build nor a
server started from the pack can list the bucket. `plan` and `items` make no request to anyone;
only `list`, `fetch` and `update` do, and `fetch` also downloads nf-co.re's catalog and docs.

## From scratch

> **A from-scratch build reads the bucket, and every request is billed to the bucket's account.** Do it for a
> new snapshot, once, and keep the working folder so that nobody has to do it again.

```sh
make list LIST=yes BASE_HOME=work/listing-home   # lists the whole bucket
make plan  WORK=work                                 # what the fetch would ask for; no request
make fetch FETCH=yes WORK=work                       # the run and task files, each object once
make record WORK=work
```

The fetcher (`megatests/harvest/fetch.py`) prints its plan before the first request and stops if a
round would ask for more than its limit in `megatests/pipeline.py`. It keeps every object it
gets, stored by key and byte range, and a row for every object that was gone, written as each
finishes, so a rerun asks for nothing twice and an interrupted run resumes. A cached object is
the one a listing names only when its size and ETag are the listing's: a report replaced by a
later run's of the same length is fetched again, and a build stops if its cache holds another
object than its listing names, so no parser reads the bytes of a replaced file. A ranged read must be
answered with the range asked for, no answer is read past the bytes planned, and the stage stops
with an error if any object could not be had. It runs at most 16 requests at a time, retries a failed request five
times with a growing wait, and writes one line per request and one per run to a ledger. It reads
anonymously. Data files are never downloaded: only the header ranges named above.
Those header reads are made by this showcase's scripts. Varve itself never reads file contents.

## Update the record to a new listing

`make update` brings an existing record up to the bucket as it is now, without rebuilding it:

```sh
make update DRY_RUN=yes WORK=work     # what changed since the record's listing, and what a fetch would ask for
make update LIST=yes WORK=work        # one new listing, the new and changed run files, then only the changed paths
make pack NO_EXPECT=yes WORK=work NAME=nf-core-<date>-<label>
```

It needs the `WORK` folder of the last build or update: `home`, `loaded.json` (the items as
loaded) and the raw cache. What it does:

1. **Lists the bucket once** (about 6,700 list requests, $0.03 to its owners) into the record's
   home. Varve keeps the listing before it. A dry run never lists; it compares the two listings
   the home already holds.
2. **Compares the two listings** by key, size and ETag, and prints the new, changed and deleted
   objects and the folders they mean: results folders with new or changed run files, new results
   folders, task folders, work folders and cache sessions that appeared or are gone.
3. **Fetches only what the cache lacks.** The fetch plan is made from the new listing, and the
   cache is keyed by key, listed size, ETag and range, so an object fetched before is never
   asked for again and one that was replaced, even at the same size, is. A cached file from
   before the cache recorded ETags is fetched again when the comparison marks its key changed.
   Without `LIST=yes` nothing is fetched, and the update stops if a cached run file changed. The same limits stop a plan that is too large.
4. **Builds the items** from the new listing and the cache, then merges them into the loaded
   items path by path (`megatests/update.py`):

   | A path | Becomes |
   |---|---|
   | is not in the record | registered from the build |
   | has a new or changed object under it | derived again from the build: facts, description, tags. Parents are covered, since their subfolders' objects are under them |
   | has nothing new or changed under it | left exactly as it is. Files that were only deleted do not change what a run did |
   | has no object left in the listing | kept, with every fact, and marked `folder.state=removed` and `removed.as-of=<date>`. Nothing is unregistered: the record of a folder outlives the folder, as Varve keeps a registered path whose storage is absent. `varve find megatests: -q 'folder.state:removed'` lists them, for whoever decides to unregister |

5. **Revises** the merged items (links to folders that are now gone become plain facts), stores
   the new listing's totals (`analyze`, Varve 0.4 on), and **writes only the items that differ**
   from the last load. A description someone changed in the
   meantime is kept. Sizes and file counts move by themselves, because Varve reads them from
   the listing in use. The views' answers are computed again.
6. **Checks** the record. `make pack NO_EXPECT=yes` then packs it under a new name.

Run it a second time with no change in the bucket and it fetches nothing and writes nothing but
the root. There is no schedule: it is one local command, which a scheduler could run later.
Because unchanged and removed paths keep their facts, an updated record is deliberately not the
same as a build from scratch on the new listing, which would have forgotten every run whose files
have expired; the paths that were derived again are the same in both.

An update costs the bucket's owners one listing and one GET per new or changed run or task file:
the one of 9 December 2026 was 6,670 list requests and 16,317 GETs for 26 MB, about $0.04.
`pack` packs a copy that holds only the listing in use.

## What was read from the bucket, and what it cost

Requests to this bucket are billed to the bucket's account. Everything this work asked of the
bucket comes to **about $0.50** at eu-west-1 list prices (list requests $0.005 per 1,000; GET
requests $0.0004 per 1,000; transfer out $0.09 per GB):

| Read | When | Requests | Bytes | Cost at list price |
|---|---|---|---|---|
| A listing of the bucket | 6 Dec 2026 | 6,523 list requests, from the lister's run report | none | $0.033 |
| Run and task files, cache records, and 802 file headers (the first 128 KB of a BAM or CRAM, 64 KB of a VCF) | 6 Dec 2026 | about 168,000 GETs, as the fetcher reported; no log was kept | about 1.6 GB | about $0.21 |
| The same files again, with the fetcher in this repository, to prove the build can be repeated | 9 Dec 2026 | 166,182 GETs, from the ledger | 1,631,922,058 | $0.213 |
| The listing the record is of | 9 Dec 2026 | 6,670 list requests | none | $0.033 |
| The run and task files that were new or changed in that listing | 9 Dec 2026 | 16,317 GETs, from the ledger | 26,044,280 | $0.009 |
| **All** | | | | **about $0.50** |

No data file was downloaded: only the header ranges named above. A build from nothing is one
listing and one fetch, about $0.25.

The ledger of the repeated fetch, by round:

| Round, 9 Dec 2026 | Requests | Found | Gone (404) | Failed, then retried | Bytes |
|---|---|---|---|---|---|
| 1: run files and task files | 119,025 | 114,611 | 4,407 | 7 | 1,417,474,070 |
| 1: three fixed lists (cache records, MultiQC heads) | 571 | 570 | 1 | 0 | 2,810,343 |
| 2: task scripts, failed tasks' log tails, cache records | 45,784 | 43,413 | 2,367 | 4 | 133,446,421 |
| 3: file headers | 802 | 802 | 0 | 0 | 78,191,224 |
| All | 166,182 | 159,396 | 6,775 | 11 | 1,631,922,058 |

The 11 failed requests were network errors; each was retried and is counted, though a request
that never reached S3 is not billed. Running the same command again makes no request at all.

**Browsing the hosted demo costs the bucket's owners nothing.** The demo serves a frozen copy of the record
and the listing. It has no file downloads, live listing is off in the record, and the server is
read-only, so no click reaches the bucket.

## Rules the descriptions, tags and attributes follow

The build writes one item per path. `megatests/revise.py` then applies these rules to the items,
after the build and not inside it, so the same rules apply to items built today and to items
saved from an earlier build. Running it twice changes nothing the second time. `check.py` fails a
record that breaks one.

| Rule | What it guarantees |
|---|---|
| `american-spelling` | Keys and values are spelled `tool.license`, `nf-core-catalog`, `publication-artifact`, `canceled` |
| `outcome-is-latest-run`, `parent-describes-own-run` | A folder's facts are those of the latest run recorded in its own `pipeline_info/`. A results folder whose variant subfolders record their own runs carries its own run's facts, not the tree's, and the number of variants with a later run in `nextflow.variants-with-later-runs` |
| `run-facts-are-attributes` | The outcome, failure class, Nextflow version, Fusion and parameters of a run are attributes, never tags, so nothing about a run flows down the tree or into a total. A task folder carries `nextflow.run-status`, how the run it belongs to ended, where the task was linked to a run that left a report |
| `failure-as-observed` | `nextflow.failure` is a reading of an exit code or a message, `nextflow.failure-basis` says of which, and `error.reason` holds what was observed (see below) |
| `retired-key` | No path carries the tag `edam.format`; `data.format` is the key |
| `platform-address` | `params.input` is absent where it would be an address inside the community's Seqera Platform workspace |
| `source-named`, `reviewed-wording` | Every description names its source, and a reviewed folder's description is the text of `data/reviewed-folders.json` |
| `named-after-dev` | A folder named `results-dev-<something>` is not described as the dev branch's folder; its `nf-core.ref` is `other` |
| `typo` | Known typos in quoted documentation are fixed |
| `link-target-present`, `work-dir-note` | `nextflow.work-dir` and `error.task-dir` hold a path within the storage and name folders the listing holds. Where the listing has no such folder the fact is kept as `nextflow.work-dir-removed` or `error.task-dir-removed`, in plain text, and the description says the work directory is not in the listing |
| `local-times` | `nextflow.started` is the launcher's local time as Nextflow printed it, with no zone |
| `failed-in` | `nextflow.failed-in` is the failing process as a line of facts shows it (`RSEM_CALCULATEEXPRESSION (S1)`); `error.process` is the full name |
| `describes-the-place` | A results folder's description says what the folder is. The outcome, counts, dates, duration and Nextflow version of its runs are attributes: `nextflow.latest-status`, `nextflow.runs`, `nextflow.runs-succeeded`, `nextflow.runs-failed`, `nextflow.started`, `nextflow.duration-s`, `nextflow.version` |
| `task-describes` | A task folder's description names the process as Nextflow writes it (`LEAFCUTTER_DIFFERENTIALSPLICING on GS689-PC3E`), then says what its module does. Exit code, duration, peak memory and the error line are attributes |
| `no-sizes`, `empty-folder` | No description states a size or a count; a folder that holds only empty folder markers says so and carries no description of a tool |
| `lead`, `latest-recorded-run` | Wording: a description leads with what tells the path from its neighbors, and a run is "the latest recorded run", never "the run that wrote it" |

### How a failure is read

`nextflow.failure` is a reading, not a diagnosis. Nothing here looked at a log beyond the report's
error box and a task's exit code.

| `nextflow.failure-basis` | The class was read from | Classes | `error.reason` |
|---|---|---|---|
| `message-pattern` | the words of the report's error message, matched against a short list of patterns | `container-exit` (AWS Batch's "Essential container in task exited", which says a container stopped and not why), `terminated` (SIGTERM), `timeout`, `out-of-memory`, `pipeline-code`, `missing-output`, `container-setup`, `input-staging`, `spot-reclaimed`, `parameter-validation`, `cloud-config`, `tool-error` | the message; for `container-exit` with the exit code before it: `container exited with code 1: Essential container in task exited` |
| `exit-code` | the failing task's exit code alone | `out-of-memory` (137), `terminated` (143, 130); on a task folder also `tool-error` (any other code) | `exit code 137 (killed, often out of memory)`, `exit code 143 (terminated)` |
| `no-exit-code` | a task folder that has no exit code file | `interrupted` | none |
| `report-status` | a report that says the run failed, with a message no pattern matched or none | `other` | the message, where there is one |

In the record of 9 December, the latest recorded run failed in 535 results folders: 207 read
`container-exit`, 65 `terminated`, 53 `pipeline-code`, 39 `other`, and 171 one of nine more
classes. Of 1,187 task folders with a class, 586 read `terminated` (exit code 143) and 517
`interrupted`.

`nf-core.ref` says what a results folder's name refers to: `release` (the commit of a release),
`commit` (another commit), `dev` (the folder `results-dev`), `test-profile` (a folder named
`results-test-<commit>`, where runs with the small `test` profile write) and `other`.

## Saved views

Kept in readable form in [`data/record-settings.json`](data/record-settings.json) with the
storage's description and the header attributes. `load.py` writes each view on the storage root
as `ui.view.<slug>`, with a short answer computed from the record just loaded; `check.py`
recomputes the answers and fails if one is stale.

| # | Title | Question | Query | Answer in the record of 9 December |
|---|---|---|---|---|
| 1 | A results folder and its run | Which run is recorded in this folder? | `path:rnasplice/results-dev/` | rnasplice dev branch: its run, failing task and work directory |
| 2 | Results folders by latest run, newest first | Which results folders have the most recent runs? | `results folders @nextflow.started:*`, sorted by `-@nextflow.started` | 1,450 results folders · latest: rnasplice, 9 Dec |
| 3 | Work and results | How much is work, and how much is results? | grouped by `area` | results 34 TiB · work 23 TiB · 6 more |
| 4 | Storage by pipeline, results and work | Which pipelines hold the most data, results and work together? | grouped by `nf-core.pipeline` × `area` | results, work and the rest: rnaseq 16 TiB · sarek 10 TiB · 110 more |
| 5 | Failed runs whose task folder is in the listing | Which failed runs still have the failing task's folder? | `results folders @nextflow.latest-status:failed @error.task-dir:*`, sorted by `-@nextflow.started` | 8 results folders · latest: rnasplice, 9 Dec |
| 6 | Failed runs by failure class | How do the failed runs' reports read? | `results folders @nextflow.latest-status:failed`, sorted by `@nextflow.failure` | 535 results folders · container-exit 207 · terminated 65 · 11 more |
| 7 | Tasks by peak memory | Which tasks reached the highest peak memory? | `folder.kind:task @task.peak-rss-bytes:*`, sorted by `-@task.peak-rss-bytes` | 25,421 task folders · highest: hmftools 166 GiB |
| 8 | Storage by kind of data | What kinds of data take the most space? | `data.kind:*`, grouped by `data.kind` | alignments 37 TiB · reads 9.2 TiB · 23 more |
| 9 | Largest results folders whose latest run failed | Which results folders whose latest run failed hold the most data? | `results folders @nextflow.latest-status:failed`, sorted by `-size` | 535 results folders · largest: genomeassembler 1.1 TiB |

"Results folders" is `(direct:folder.kind:results-folder OR direct:folder.kind:results-variant)`:
the kind set on the folder itself, so task and output folders that inherit a tag from a run's
folder are never listed as runs. What the views count:

- **A run's time** is its own start, from its report or the time stamp in its trace's name. It
  is never a registration time or an object's date.
- **Failed** is the attribute `nextflow.latest-status` of the folder a run is recorded in. It
  includes folders whose latest recorded run failed after an earlier one succeeded. A folder's
  size is everything in it now, whichever run put it there.
- **No view totals bytes by a fact of a run.** The grouped views group by tags that are true of
  everything below the folder that sets them (`area`, `nf-core.pipeline`, `data.kind`); the views
  of failed runs are lists. Attributes do not group.
- **Group totals** come from the inventory and count each file once, under the nearest registered
  path.
- **CPU hours** sum correctly: each run is the latest recorded run of exactly one folder, which
  `check.py` asserts.

## Secrets

Params files can hold credentials such as webhook addresses; the build never stores them. Three
things keep such values out of the record:

1. **An allow-list.** The parser keeps eleven named parameters of a params file and drops the
   rest before any table is written (`megatests/harvest/run_files.py`, `KEPT_PARAMS`). Of those,
   the record gets `genome`, `aligner`, `tools`, `input` and the profile description. The raw
   files stay in the working folder as fetched.
2. **A refusal at build time.** `build_items.py` drops any value that matches a secret pattern and
   refuses to write output that contains one.
3. **A scan of the result.** `check.py` runs `scan.py` over the record's database file and its
   exported paths, with the same list of 16 patterns the build refuses by (webhooks, tokens, keys, signed URLs, platform API addresses,
   local paths), and fails the build on a hit. It prints the pattern's name, never the value.

The working folder's raw cache holds the files as fetched. Never commit or share it.

## Limits and known gaps

- **"Latest recorded run"** is the latest launch recorded in a folder's own `pipeline_info/`.
  Output directories are reused: `sarek/results-dev/` records 115 runs. A folder's size is
  everything in it at the listing, whichever run put it there, and a failed outcome does not mean
  the folder's files came from the failed run.
- **Reports before about 2021 were overwritten** by the next run in the same folder, so an early
  run can be missing, and 64 results folders have no report at all.
- **Links to work directories.** In the listing of 9 December 82 results folders still have
  their work directory, and 8 failed ones their failing task's directory.
- **List totals.** In a list of nested folders the total row of the UI adds each file once, under
  the nearest registered path, so it can be smaller than a row's own inclusive size. Views whose
  filter matches only run folders are therefore measured in paths, not bytes.
- **Task folders' facts come from files fetched on 6 December 2026**, some of which are not in
  the listing of 9 December: 1,143 of the 27,231 task folders are marked `folder.state=removed`.
  A build from nothing today describes that many fewer tasks. The served record is therefore built from saved items plus
  the rules above, and the update procedure keeps a path's facts when its files are gone.
- **Unlinked tasks.** 3,474 task folders could not be linked to a run through the cache, a trace
  or folder names (`nextflow.run-link-basis=none`), and 6,265 are linked to a results folder
  that has no run report. Neither carries `nextflow.run-status`.
- **Output docs.** 933 output folders have neither a docs match nor a module match. A folder's
  docs version is the release's where there is one, else the nearest by date, marked as inferred.
  `genomeassembler/results-234fd82…` holds another pipeline's outputs and is described against
  the wrong docs.
- **Inferred facts say so** in a `*-basis` attribute: a genome from a contig length, a tool from
  a folder's name, a lifecycle rule read from object dates.
- **Monthly cost figures** in the UI are storage at rest at eu-west-1 list prices of 24 November
  2026. A bill can be lower.
- **The scripts under `megatests/catalog`, `harvest` and `items`** are run in order by
  `pipeline.py`; each reads and writes shared DuckDB tables and is not a library of functions.
  The rules above are applied by `revise.py` after them, not by the scripts that write the text.
- **The folder `/`** (a key that begins with a slash) and six cloud-cache sessions are in the
  saved items and are not produced by a build from nothing.

## Credit, sources and licenses

- The bucket and everything in it belong to **[nf-core](https://nf-co.re)**. Its
  [catalog of pipelines and modules](https://nf-co.re/pipelines) and its output documentation
  are quoted in descriptions marked `nf-core-docs` and `nf-core-catalog` (MIT license).
- **[Nextflow](https://www.nextflow.io)** wrote the run files the build reads.
- [`data/edam-format-labels.csv`](data/edam-format-labels.csv) is an extract of the [EDAM ontology](https://edamontology.org) under CC BY-SA 4.0, not under this repository's Apache license. [THIRD_PARTY.md](THIRD_PARTY.md) has the source, license and changes of every third-party input.
- 83 descriptions of folders outside the usual layout were written by an AI agent that reviewed
  91 such folders' file names ([`data/reviewed-folders.json`](data/reviewed-folders.json)); they are
  marked `ai-review`.
- This is an independent snapshot made by Varve Systems Ltd from public data. It is not affiliated with or
  endorsed by nf-core or Seqera, and it is not nf-core's own record of its bucket. Corrections
  are welcome at hello@varve.io.

## Files

| | |
|---|---|
| `Makefile` | shorthand for `megatests/pipeline.py STAGE` |
| `megatests/pipeline.py` | every stage and the order they run in |
| `megatests/catalog/` | nf-co.re's pipelines, modules and output docs, joined to the listing |
| `megatests/harvest/` | the bucket's run and task files: the fetch plan, the fetcher, the parsers |
| `megatests/items/` | one registration item per path; the taxonomy page |
| `megatests/revise.py` | the rules the descriptions, tags and attributes follow, applied after the build |
| `megatests/record.py` | the offline `varve` wrapper; exports a record; computes view answers |
| `megatests/{load,check,scan,compact,pack,compare,input_manifest}.py` | the record tools |
| `data/record-settings.json` | storage settings, expected counts, featured keys, header attributes, the saved views (7 KB, hand-maintained) |
| `data/reviewed-folders.json` | the review of 91 folders outside the usual layout: key, description, kind, confidence (26 KB, an input) |
| `data/edam-format-labels.csv` | EDAM ids and labels (118 KB, CC BY-SA 4.0; see `THIRD_PARTY.md`) |
| `THIRD_PARTY.md` | source, license and changes of every third-party input and quoted text |
| `scan-allow.tsv` | the look-alikes the secret scan expects in tests and pattern files |
| `data/fetch-list-*.tsv` | three fixed lists of keys fetched with round 1: sampled cache records, one whole cache session, MultiQC report heads (60 KB) |
| `data/input-checksums.json` | checksums of the listing and the items behind the pack (1 KB) |
| `docs/stages.md`, `docs/runbook.md` | stages and scripts; rebuild, compare, pack, scan |
| `docs/taxonomy.md` | every kind, tag key and attribute key with counts and sources; written by `make taxonomy` from a build and committed so it can be read without one |
| `requirements.txt` | pinned Python packages with hashes, from `requirements.in` |
| `tests/` | the revisions, the record tools end to end on a made-up record, the fetcher, the header readers |

Nothing a build generates is committed except `docs/taxonomy.md` and the checksums. Working
folders, caches, records and packs are ignored by Git and belong outside the tree.
