# Varve on a Nextflow pipeline bucket

Pipelines fill buckets with folders that do not say which run wrote them. Nextflow does keep a
record of each run, in a `pipeline_info/` folder beside the results: an execution report, a trace,
the parameters, the software versions. The scripts here read those files and write what they say
into [Varve](https://github.com/varveio/varve) as ordinary descriptions, tags and attributes, so
that a results folder can be traced to its latest recorded run.

One folder of nf-core's public test bucket, as the [hosted demo](https://demo.varve.io/nf-core/)
shows it: `rnasplice/results-dev/` holds 99 GiB in 67,450 files. 5 runs are recorded in it and 2
succeeded. Its latest recorded run, `stoic_kirch`, failed after 1h 48m and 119.9 CPU-hours in
`LEAFCUTTER_DIFFERENTIALSPLICING (GS689-PC3E)` with exit code 1. The folder links to that branch's
work directory (638 GiB in 72,034 files) and to the failing task's own directory (96 MiB in 48
files), which is registered with the command it ran. The 99 GiB are what all five runs left there,
not what the failed one wrote. None of that is in the folder's name. Work directories in this
bucket appear to be removed after about 30 days, so most older runs have none in the listing; the
record keeps the directory's name as a plain fact and says it is not in the listing.

```
 your bucket                      these scripts                        Varve
 ───────────                      ─────────────                        ─────
 results/…/pipeline_info/   ─►   read the report, trace,        ─►   one registered path per
   execution_report_*.html       params and versions files           results folder:
   execution_trace_*.txt         of the latest recorded run          description
   params_*.json                                                     attributes  outcome, run name,
   *versions*.yml                                                                duration, CPU hours,
                                                                                 failure, work dir
 the bucket's listing       ─►   varve refresh, or an           ─►   size and file count
                                 inventory                           of each folder
```

Varve has no Nextflow code. Everything Nextflow-specific is in this folder.

- **[Use it on your own Nextflow bucket](#use-it-on-your-own-nextflow-bucket)**: two small
  scripts, for any layout.
- **[The build behind the hosted demo](../showcases/nf-core-megatests/)**: a worked case for one bucket,
  38,951 registered paths over a listing of 5,052,602 files. Not needed for the above.

## Use it on your own Nextflow bucket

You need Python 3.10 or later (standard library only), [Varve](https://varve.io/docs/guide/install)
v0.3.0, and, for a bucket, the AWS CLI.

```sh
# 1  Add the bucket to Varve. This lists nothing; list permission is enough later.
varve storage add s3://BUCKET --s3-region REGION --slug lab

# 2  Copy the run files of one prefix: reports, traces, params, versions, by file name.
./fetch_run_files.py s3://BUCKET/results/ /tmp/run-files

# 3  See what would be registered, then register it.
./register_runs.py /tmp/run-files lab:results/ --dry-run
./register_runs.py /tmp/run-files lab:results/

# 4  Measure the folders. This lists that prefix, billed to your account.
varve refresh lab:results/

# 5  Look.
varve show lab:results/batch12/
varve find lab: -q '@nextflow.latest-status:failed'
varve ui
```

Results on a disk need no copy: `varve storage add /data/results --slug lab`, then
`./register_runs.py /data/results /data/results`.

`register_runs.py SOURCE TARGET` finds every folder under `SOURCE` that holds a `pipeline_info/`
folder with a report or a trace, at any depth and under any names, and registers it at the same
relative path under `TARGET`. Nothing is hard-wired to nf-core's `results-<commit>/` layout:

| Your layout | Found as |
|---|---|
| `results/pipeline_info/` | the prefix itself |
| `rnaseq/results-<commit>/pipeline_info/` | one folder per commit |
| `project/2026/run7/pipeline_info/` | one folder per run |
| run files in a folder with another name | pass `--info-dir NAME` |

The scripts read only local copies and write only to the Varve record on your machine. They never
change the bucket. To try the full flow offline without AWS access, point `register_runs.py` at the
bundled made-up bucket in [`tests/fixtures/bucket`](tests/fixtures/bucket), as shown below.

### What you get

This is the output on the made-up bucket in [`tests/fixtures/bucket`](tests/fixtures/bucket), which
has two pipelines and five runs, with Varve v0.3.0. The end-to-end test registers the same bucket
and checks these values.

```console
$ ./register_runs.py tests/fixtures/bucket lab:
found 4 folders with a pipeline_info/, holding 5 recorded runs
created    lab:demux/2026/run7/
created    lab:demux/2026/run8/
created    lab:rnaseq/results-1111111/
created    lab:rnaseq/results-2222222/
done: 4 created

$ varve show lab:rnaseq/results-1111111/
Path:           lab:rnaseq/results-1111111/
Description:    Latest recorded run sleepy_curie failed on 2026-01-10 after 4h 30m (41 tasks succeeded, 1 failed; 212.4 CPU hours). It failed in RSEM_CALCULATEEXPRESSION (SAMPLE_B): Job attempt duration exceeded timeout.
Registered:     2026-12-10 10:39 UTC
Attributes:     description.digest=933696faa3e0
                description.source=facts
                error.message=Job attempt duration exceeded timeout
                error.process=EXAMPLE_RNASEQ:RNASEQ:QUANTIFY:RSEM_CALCULATEEXPRESSION (SAMPLE_B)
                error.task-dir=s3://example-lab/work/rnaseq/work-1111111/39/e227717d851ac8df4dd3f5c2773b6d/
                error.task-hash=39/e22771
                git.revision=1.2.0
                nextflow.commit=a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4a1b2c3d4
                nextflow.completed=2026-01-10T12:30:42
                nextflow.cpu-hours=212.4
                nextflow.duration-s=16230
                nextflow.failure=timeout
                nextflow.failure-basis=message-pattern
                nextflow.latest-status=failed
                nextflow.profile-full=test_full
                nextflow.repository=https://github.com/example/rnaseq
                nextflow.run-name=sleepy_curie
                nextflow.runs-recorded=1
                nextflow.session=0a1b2c3d-1111-4222-8333-444455556666
                nextflow.software=example/rnaseq v1.2.0; fastqc 0.12.1; Nextflow 25.04.6; rsem 1.3.1; samtools 1.21; star 2.7.11b
                nextflow.software-basis=latest-run
                nextflow.software-count=6
                nextflow.started=2026-01-10T08:00:12
                nextflow.tasks-cached=0
                nextflow.tasks-failed=1
                nextflow.tasks-succeeded=41
                nextflow.version=25.04
                nextflow.version-full=25.04.6
                nextflow.work-dir=s3://example-lab/work/rnaseq/work-1111111/
                params.aligner=star_rsem
                params.genome=GRCh38
                params.input=https://example.org/samplesheets/full.csv
Path measured:  never

$ varve find lab:
PATH                         KIND  FILES  SIZE  REFRESHED
lab:                         —         —     —  never
lab:demux/2026/run7/         —         —     —  never
lab:demux/2026/run8/         —         —     —  never
lab:rnaseq/results-1111111/  —         —     —  never
lab:rnaseq/results-2222222/  —         —     —  never

$ varve find lab: -q '@nextflow.latest-status:failed'
PATH                         KIND  FILES  SIZE  REFRESHED
lab:rnaseq/results-1111111/  —         —     —  never
```

The first `find` lists five paths: the four folders the script registered and `lab:`, the bucket's root,
which `varve storage add` registered. Sizes are empty because the made-up bucket does not exist. On
yours, `varve refresh` fills them. The second filters by an attribute, with the query language:
the one folder whose latest recorded run failed.

Every fact of a run is an attribute, on the folder it was read in. Varve's tags flow down to every
registered folder below and a total by tag adds their bytes, so a tag `failed` on a results
folder would count everything under it as failed. The script writes tags only with `--nf-core`,
for the pipeline and the release, which are true of everything below.

A second run changes nothing (`unchanged` four times). After new runs, copy the run files again
(`fetch_run_files.py` downloads only what changed) and run `register_runs.py` again: it reads every
local `pipeline_info/` again, which costs nothing, registers new folders and updates the facts of
those with a newer run.
If someone has changed a description in the meantime, in the browser or with `varve edit`, the
script keeps their text and still updates the tags and attributes.

### Which Varve

The scripts are tested with **Varve v0.3.0**. Its query language filters and sorts by attribute
(`varve find lab: -q '@nextflow.cpu-hours:>100' --sort @nextflow.cpu-hours`), and its UI shows
durations and sizes by key suffix (`4h 30m`), `nextflow.work-dir` and `error.task-dir` as links
to those folders, a query bar, attribute columns and saved views. `varve show` prints the stored
value, so `nextflow.duration-s` reads `16230` there.

A record written with v0.1.0 or v0.2.0 keeps what they registered: the first v0.3.0 command that
opens it upgrades it in place, and the earlier releases refuse it afterwards. Back it up first if
you might go back.
[docs/conventions.md](docs/conventions.md) has the conventions.

### How the facts map to Varve

| Source file in `pipeline_info/` | Field | Key | Kind | The UI shows |
|---|---|---|---|---|
| `execution_report_*.html` | run name in the title | `nextflow.run-name` | attribute | text |
| | "completed successfully" or "unsuccessfully" | `nextflow.latest-status` (`succeeded`, `failed`) | attribute | text; a filter in the query language |
| | Run times | `nextflow.started`, `nextflow.completed` (local time as printed, no zone), `nextflow.duration-s` | attributes | text; `4h 30m` |
| | CPU-Hours | `nextflow.cpu-hours` | attribute | hours, summed in totals |
| | task counts in the progress bar | `nextflow.tasks-succeeded`, `-failed`, `-cached`, `nextflow.retries` | attributes | counts |
| | Work directory | `nextflow.work-dir`, the address as printed, ending with `/` | attribute | a link to the work folder |
| | Workflow session, repository, revision, commit hash, profile | `nextflow.session`, `nextflow.repository`, `git.revision`, `nextflow.commit`, `nextflow.profile-full` | attributes | text |
| | Nextflow version | `nextflow.version` (`25.04`), `nextflow.version-full` | attributes | text |
| | `-resume` in the command | `nextflow.resumed` | attribute | yes |
| | the error box: process, "Caused by", "Work dir" | `error.process`, `error.message`, `error.task-dir` | attributes | text; a link to the failing task's folder |
| | the error message, read as a class | `nextflow.failure` (`timeout`, `out-of-memory`, `tool-error`, …), `nextflow.failure-basis=message-pattern` | attributes | text; a filter in the query language |
| `execution_trace_*.txt` | the FAILED row | `error.task-hash`, `error.exit-code` | attributes | text, number |
| | rows by status; realtime × cpus | fills the task counts, CPU hours and status when there is no report; then `nextflow.status-basis=trace` | attributes | |
| `params_*.json` | `input`, `genome`, `aligner`, `tools`, and any `--param NAME` | `params.NAME` | attribute | text or a link |
| `*versions*.yml` | each tool and version | `nextflow.software`, `nextflow.software-count`, `nextflow.software-basis` (`latest-run`, or `folder` when the file is shared by several runs) | attributes | text, count |
| (the folder) | launches found, by the time stamps in the file names | `nextflow.runs-recorded`; `nextflow.launch-time-basis` and `nextflow.latest-uncertain` when a name has no time stamp | attributes | count |
| (the script) | the sentence it wrote, and its fingerprint | description, `description.source=facts`, `description.digest` | | |


The naming conventions behind these keys (unit suffixes such as `-s` and `-bytes`, the `error.`
namespace, values that become links) and the `ui.*` display settings are in
**[docs/conventions.md](docs/conventions.md)**.

`nextflow.failure` is a reading, not a diagnosis: the script matches the error message against a
short list of patterns, and `nextflow.failure-basis` says so. `error.message` holds the words
themselves.

The script owns the attributes under `nextflow.`, `error.`, `params.`, `git.revision` and `description.`. On a
rerun it removes one of these that it wrote before and no longer writes (and the tags
`nextflow.run-outcome`, `nextflow.failure` and `nextflow.version` of an earlier form of the script), so a folder whose run
failed and later succeeded loses its `error.*` facts. Keys under any other name are never touched.

### nf-core pipelines

For runs of [nf-core](https://nf-co.re) pipelines on your own data, add `--nf-core`:

```sh
./register_runs.py /tmp/run-files lab:results/ --nf-core
```

Each run folder also gets the tags `nf-core.pipeline` (`rnaseq`), `nf-core.release`
(`rnaseq@3.14.0`) and `nf-core.ref` (`release`, `dev` or `commit`), and for a release the
attribute `nf-core.docs-url`, the address of that release's output documentation. They are read
from the run's own files: the repository and revision in the report, and the
`nf-core/<pipeline>` entry of the software versions file. Nothing is taken from folder names and
nothing is fetched. `varve find lab: --group-by nf-core.release` then totals storage per release.

Not here yet: descriptions of the standard output folders (`fastqc/`, `multiqc/`) from each
release's output docs, and tool tags from nf-core's module catalog. Code that does both exists
in the [build behind the hosted demo](../showcases/nf-core-megatests/), tied to that bucket's
layout; it will move here as a small library once it identifies a release from the run's files.
Reading task folders in a work directory (command, exit code, peak memory) is in the same state.

### What Nextflow must have written

The script reads files Nextflow writes only when asked to. The
[execution report and trace](https://www.nextflow.io/docs/latest/reports.html) are options of a
run: `-with-report` and `-with-trace` on the command line, or the matching settings in the
configuration, as that page describes. nf-core pipelines turn both on and write them, with
a params file and a software versions file, to `<outdir>/pipeline_info/`. For another pipeline,
point the two options at a `pipeline_info/` folder under your output directory, or pass
`--info-dir` with the name you use.

### Parameters, confidentiality and secrets

Core Varve (`varve refresh`) reads storage metadata only (keys, sizes, timestamps, storage classes)
and never opens file contents. These scripts are an adapter on top of Varve: `fetch_run_files.py`
downloads Nextflow's run files from `pipeline_info/`, and `register_runs.py` reads them locally.
Execution reports, error messages and paths can contain internal names or command output, so review
what was written to your record before sharing it.

Parameter files can hold credentials such as webhook addresses and tokens, and e-mail addresses. The script
copies the values of four parameters (`input`, `genome`, `aligner`, `tools`) and nothing else.
`--param NAME` adds one, `--no-params` copies none. A parameter whose name says it holds a
webhook, a token, a secret, a password, an API key or an e-mail address is refused even when
asked for, and so is any value shaped like a credential or a signed URL. Keep the folder `fetch_run_files.py` wrote private and delete it when you are done.

### Limits

- **Reused output directories.** Nextflow writes into an output directory as often as it is
  launched there. The scripts describe the *latest recorded run* in a folder and count the
  launches found (`nextflow.runs-recorded`). They do not say which run wrote which file, and a
  folder's size is everything in it now. A folder whose latest recorded run failed can still hold
  outputs from an earlier successful run: treat it as a candidate to inspect, not proof the folder
  is safe to delete.
- **Which files are one launch.** A report and a trace are one launch when their names carry the
  same time stamp, as Nextflow and nf-core write them (`execution_report_2026-01-10_08-00-00.html`).
  File modification times are never used: a copy changes them. Files without a time stamp are
  one launch only if there is one report and one trace; its time is the start the report prints.
  If a launch has no time at all and the folder holds others, the folder is marked
  `nextflow.latest-uncertain` and its description says so.
- **Outcome.** It is the banner of Nextflow's report. With only a trace it is `failed` if a task
  failed or was aborted, `succeeded` only if every task completed or was cached, and otherwise
  `unknown`; `nextflow.status-basis=trace` marks it.
- **Times have no zone.** The report prints the launcher's local time and no offset, so
  `nextflow.started` is `2026-01-10T08:00:12`, not a UTC instant.
- **Software versions** are a fact of the folder when its versions file is shared by several runs
  (`nextflow.software-basis=folder`): each run overwrites it.
- **Overwritten or missing reports.** A run that was killed hard leaves no report, and a pipeline
  that names its report without a time stamp overwrites the last one.
- **The failing task's directory** comes from the report's error box. A trace alone gives only the
  short task hash (`error.task-hash`).
- **Work directories are not walked.**
- `fetch_run_files.py` is `aws s3 sync` with file-name filters under `pipeline_info/`. Sync copies
  a file again when its size differs or the object is newer than the local copy, so a report
  replaced by one of the same length is copied again unless something else has touched the local
  file since; it compares times, not contents. If in doubt, copy into an empty folder. It passes on
  only a few aws flags (`--profile`, `--region`, `--endpoint-url`, `--no-sign-request`, `--dryrun`
  and the like) and refuses any that could change which files are copied. `--print` shows the
  quoted command. The tests check the command it builds; they do not run it against a bucket.
- If the record cannot be read, the script writes nothing and exits 3.

## The build behind the hosted demo

[`showcases/nf-core-megatests/`](../showcases/nf-core-megatests/) is a separate, much larger thing: the build of the
record the hosted demo serves, for nf-core's public test bucket. It is a worked case, not a
template, and nothing above depends on it.

| Capability | `register_runs.py` | `+ --nf-core` | `showcases/nf-core-megatests/` |
|---|---|---|---|
| Latest recorded run facts (status, duration, CPU hours, failure, work dir, software versions, allow-listed params) | Yes | Yes | Yes |
| `nf-core.pipeline`, `nf-core.release`, `nf-core.ref`, output docs link | — | Yes (from run files, no network) | Yes (from bucket layout + nf-co.re catalog) |
| Output-folder descriptions matched from nf-core docs, module tags, EDAM vocabulary | — | — | Yes (bespoke to this bucket) |
| Work-directory task-folder inspection (`.command.*`, peak memory) and BAM/CRAM/VCF header reads | — | — | Yes (bespoke to this bucket) |

## Credit and independence

The demo's bucket, `s3://nf-core-awsmegatests`, and everything in it belong to
[nf-core](https://nf-co.re), the community that maintains curated Nextflow pipelines and keeps the
output of their full-size tests there. [Nextflow](https://www.nextflow.io) writes the run files
these scripts read. The showcase is an independent snapshot made from public data. It is not
affiliated with or endorsed by nf-core or Seqera, and it is not nf-core's own record of its bucket.

## Files

| | |
|---|---|
| [`register_runs.py`](register_runs.py) | the command: find run folders, build items, register them |
| [`run_files.py`](run_files.py) | the parsers (report, trace, params, versions) and the item builder |
| [`fetch_run_files.py`](fetch_run_files.py) | copy only the run files of an S3 prefix |
| [`docs/conventions.md`](docs/conventions.md) | keys, unit suffixes, links, descriptions, `ui.*` display settings |
| [`tests/`](tests/) | unit tests, a made-up bucket, an end-to-end run into a fresh record, a scan of this folder for secrets |
| [`requirements-dev.txt`](requirements-dev.txt) | `pytest` and `ruff`, for the tests; the scripts need neither |

## License

Apache-2.0, as Varve. See [LICENSE](../LICENSE).
