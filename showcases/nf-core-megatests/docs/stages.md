# Stages

The build goes from a listing of the bucket to a packed Varve record in nine stages. Each has
one command, stated inputs and outputs, and a line of counts when it ends. Everything a stage
writes is under the working folder `WORK`; nothing is kept anywhere else.

```
 listing ─► catalog ─► harvest ─► joins ─► build ─► revise ─► load ─► check ─► pack
 (bucket)   (nf-co.re)   (bucket)                     items     record            archive
```

Module names on this page are files under `megatests/`, and `megatests/pipeline.py` runs them in
this order. Only **listing** and **harvest** read the bucket, and only when asked to (`make list LIST=yes`,
`make fetch FETCH=yes`). Every other stage reads local files. The stages from **revise** on run
the `varve` binary with no credentials and a proxy that refuses every connection (`record.py`).

| # | Stage | Command | Reads | Writes |
|---|---|---|---|---|
| 1 | listing | `make list LIST=yes` | the bucket: every object's key, size, date and storage class (about 6,500 list requests) | a Varve home with the bucket and its inventory: `BASE_HOME` |
| 2 | catalog | `make items`: catalog | `nf-co.re/pipelines.json`, `components.json`, one output docs page per release in use; the listing | `WORK/ext/`, `WORK/catalog/b.duckdb`, `WORK/catalog/cache/` |
| 3 | harvest | `make items`: harvest | the listing; under `make fetch FETCH=yes`, the bucket's run and task files | `WORK/harvest/fetch-plan*.tsv` (the plan), `raw/` (the cache), `meta.duckdb` |
| 4 | joins | `make items`: joins | stages 2 and 3 | docs sections matched to output folders, tasks matched to modules |
| 5 | build | `make items`: build | stages 2–4, `data/reviewed-folders.json` | `WORK/build/out/items.json` |
| 6 | revise | `make revise` | items | `WORK/items.json`, `WORK/revise-report.json` |
| 7 | load | `make home analyze load` | `BASE_HOME`, `WORK/items.json`, `data/record-settings.json` | `WORK/home` (with its listing's stored totals, Varve 0.4 on), `WORK/loaded.json` |
| 8 | check | `make check` | `WORK/home` | a pass or fail per check |
| 9 | pack | `make pack` | `WORK/home` | `WORK/pack/NAME.tar.gz`, `NAME.manifest.json` |

`make record` runs 6–8. `make compare REFERENCE=…` compares the result with an export of an
earlier record.

## 1 Listing

`varve inventory create` lists the whole bucket anonymously with Swath, the lister inside Varve,
and keeps the result as Parquet in the home. The listing of 9 December 2026 has 5,052,602
objects and 65,261,772,961,943 bytes (59.4 TiB). Swath's run report counts 6,670 requests for
it, in 44 seconds.

A Varve home that holds the bucket and its inventory, and no registered path, is the build's
`BASE_HOME`. The inventory has to be made by Varve in that home: `varve inventory import` keeps
an imported listing where it is and records its absolute path, so a home with an imported
listing cannot be moved or packed.

## 2 Catalog (`megatests/catalog/`)

No bucket reads.

| Script | Does |
|---|---|
| `listing_tables.py` | parses every key of the listing into pipeline, results folder, variant, output folder, file name |
| `releases.py`, `release_folders.py` | nf-co.re's releases per pipeline; joins `results-<commit>/` folders to release commits |
| `docs_versions.py`, `docs_fetch.py` | picks the output docs version for each folder (the release's, or the nearest by date) and fetches each page once, two at a time |
| `modules.py` | nf-co.re's modules: tool, description, homepage, DOI, license, bio.tools id, EDAM terms |
| `file_kinds.py`, `file_kind_rules.py` | a kind and EDAM format per file name |
| `docs_sections.py` | splits each docs page into sections with their paths and file lists |

## 3 Harvest (`megatests/harvest/`)

| Script | Does |
|---|---|
| `metadata_files.py` | classifies metadata files in the listing: reports, traces, params, task files, cache records |
| `fetch_plan.py` | writes the fetch plan `fetch-plan.tsv`: kind, key, listed size, byte range |
| `plan_etags.py` | adds the listing's ETag to each line of a plan |
| `fetch.py` | the only script that talks to the bucket. Prints the plan, stops if it is over the limit, fetches each object once, keeps a ledger. Reuses a cached object only for the same size and ETag, and keeps nothing of an object the bucket has replaced since the listing |
| `listed_keys.py` | writes what the listing names under each cached key (size, ETag); stops the build when the cache holds another object under a listed key. The parsers read only what it vouches for |
| `run_files.py` | reports, traces, params, DAGs, versions, sample sheets, BioCompute objects, CO2 reports, MultiQC files into tables |
| `task_files.py`, `cloud_cache.py` | each task's `.command.*` files, exit code and Fusion trace; Nextflow's cloud-cache records |
| `run_task_tables.py`, `task_details.py` | one row per run and per task; tasks linked to runs through the cache, the trace, then folder names |
| `fetch_plan_tasks.py` | round 2 of the plan: every task's `.command.sh`, the tail of failed tasks' logs, every cache record |
| `file_headers.py` | round 3: the first 128 KB of one BAM or CRAM and the first 64 KB of one VCF per output folder; parses the reference genome, samples and programs from the header |
| `statistics_report.py`, `coverage_report.py` | summary tables for a person to read (`stats.md`, `catalog.md`) |

The three rounds exist because each plan depends on the round before: round 2 needs the task
table, round 3 needs the output folders of a first pass of the build. `data/fetch-list-cache-sample.tsv`,
`fetch-list-cache-session.tsv` and `fetch-list-multiqc-heads.tsv` are small fixed lists fetched with round 1 (602 lines naming 600 objects; the ledger counts 571 requests for them, since an object that round's plan also names is asked for once).

The parser keeps eleven named parameters of a params file (`KEPT_PARAMS` in `harvest/run_files.py`)
and drops the rest; the items copy five of them. The raw files stay in `WORK/harvest/raw` exactly as fetched.
**Never share or commit `WORK`.**

## 4 Joins and 5 Build

`catalog/task_modules.py`, `release_details.py`, `module_summaries.py` and
`docs_matching.py` match tasks to nf-core modules and docs sections to output folders.
`items/report_errors.py` pulls the error box out of each cached report. `items/build_items.py` merges
everything into one item per path: description, tags, attributes. It refuses to write output
that contains anything shaped like a webhook or a key. `items/taxonomy.py` writes
[`taxonomy.md`](taxonomy.md) from a build's items.

## 6 Revise (`revise.py`)

Applies the rules the descriptions and tags follow to the build's items, one named rule each, and
prints how many paths each rule changed in this run. One rule, `link-target-present`, reads the
listing to see which linked folders exist. The rules run after the build, not inside it, so the
same pass applies to items saved from an existing record. They are listed in the README and at
the top of `revise.py`.

## 7 Load (`load.py`)

Copies `BASE_HOME` to `WORK/home`, sets the slug `megatests`, turns live listing off, writes
the root's description from the items and its display settings from [`data/record-settings.json`](../data/record-settings.json), and
registers every item in batches under 800 KB. `varve register -f` measures each new path from
the inventory, so sizes and file counts come with the load. A reload with `--previous` keeps
descriptions a person changed, removes keys the build no longer sets and unregisters paths that
are gone. `--dry-run` asks Varve what each batch would do and writes nothing.

`make analyze`, which `record` and `update` run before `load`, stores the totals of the listing in
use (`varve inventory analyze`, Varve 0.4 on). Varve 0.4 sizes a group only from them, and the
saved views' answers are sizes of groups; `load` refuses an unknown size rather than write 0 B.

## 8 Check (`check.py`) and scan (`scan.py`)

Fails the build when: live listing is on; the counts differ from `data/record-settings.json`; a
view is missing, unreadable, in a retired address form, a duplicate of another, matches nothing or
carries a stale answer; a run is the latest recorded run of two folders; a folder's
status attribute and description disagree; a fact of a run (outcome, failure class, Nextflow
version, Fusion, a parameter) is a tag, or a failure class names no basis; a link attribute names a folder the listing holds nothing under; a
registered folder inherits a content tag from an output or task folder; a description uses
wording the project avoids or names no source; or the scan finds a secret pattern in the database
file or the exported paths.

## 9 Pack (`pack.py`)

Refuses a home that breaks the hosting rules (a storage with live listing on, another schema
version, a link or special file, a name outside letters, digits, `.`, `_` and `-`, more than
1.5 GiB packed or 3 GiB packed and unpacked together). Compacts the database, then writes `db/varve.db` and `inventories/` into one `tar.gz` with fixed
owners, modes and times, so the same home gives the same archive. The manifest beside it has the
archive's size and SHA-256, the Varve version, the inventory's digest, the counts, the checksum
of the inputs manifest and the revision counts. Nothing is uploaded.

## Determinism

- Items are sorted by path and written with sorted keys. Software lists, samples and run names
  are sorted where they are joined.
- No stage reads the clock into its output. Dates in descriptions are dates of runs and files.
  The pack's time stamps are the listing's; the build date is in the manifest only.
- Python packages are pinned with hashes (`requirements.txt`). The record is written by the
  `varve` named in the pack's manifest.
- Two sources can still change a from-scratch build: nf-co.re's catalog gains releases, and
  work folders under `work/` appear to leave the bucket after about 30 days. Keep `WORK` to rebuild the same items.
