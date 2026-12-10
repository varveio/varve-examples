# Varve examples

Worked examples of [Varve](https://github.com/varveio/varve) on real storage.

Varve keeps a record of storage paths: for each registered folder or prefix, a description,
tags, typed attributes, and its measured size and file count. It is one binary with a CLI, an
HTTP API and a local web UI, and it has no code for any particular tool. These examples show how
the records a tool already keeps about its own output can be joined to a bucket's listing through
Varve's ordinary commands.

## What is here

| You have | Use | What you get | Needs |
|---|---|---|---|
| **Any Nextflow pipeline**, whoever wrote it, with its results in a bucket or on a disk | [`nextflow/`](nextflow/): `register_runs.py` | each results folder traced to its latest recorded run: run name, outcome, duration, CPU hours, failing process and message, work directory | Varve v0.1.0 or later; Python 3.10, standard library only |
| **nf-core pipelines on your own data** | the same command with [`--nf-core`](nextflow/#nf-core-pipelines) | also the pipeline and release of each run, read from the run's own report and versions file, and a link to that release's output docs | the same; nothing is fetched |
| Curiosity about **how [the hosted demo](https://demo.varve.io/nf-core/) of nf-core's public test bucket was built** | [`showcases/nf-core-megatests/`](showcases/nf-core-megatests/) | the whole build of one record: 38,951 registered paths over 5 million listed files, the checks, the pack. A worked case, not a template | a build of Varve's `main`; DuckDB, pandas, BeautifulSoup; saved inputs that are not published |

The first two read only files that Nextflow and your pipelines already wrote, from a copy on
your machine, and cost nothing beyond listing and copying the small run files of your own prefix.
The third read someone else's bucket; its README says what that cost its owners.

## Layout

```
README.md               this page
LICENSE                 Apache-2.0
CONTRIBUTING.md         the checks and the rules for an example
pyproject.toml          lint and test settings for nextflow/
Makefile                lint and test for nextflow/
.github/workflows/      CI: one job for the example, one for the showcase's checks
nextflow/               Varve on a Nextflow bucket: the part to copy and adapt
  README.md             what it shows, the quick start with its output, how facts map to Varve
  register_runs.py      the command: register the runs found under a folder (--nf-core adds pipeline and release)
  run_files.py          its library: parsers for Nextflow's report, trace, params and versions files
  fetch_run_files.py    copy only the run files of an S3 prefix
  requirements-dev.txt  pytest and ruff, for the tests
  docs/                 conventions.md: key names, unit suffixes, links, ui.* display settings
  tests/                unit and end-to-end tests; fixtures/ holds two made-up buckets
showcases/
  nf-core-megatests/    the build behind the hosted demo
    README.md           what was read and what it cost, what can be rerun, the rules, limits
    THIRD_PARTY.md      source and license of every third-party input
    Makefile            shorthand for the stages
    megatests/          the Python package: pipeline.py (the stages), catalog/, harvest/, items/, record tools
    data/               small pinned inputs: record settings, reviewed folders, EDAM labels, fetch lists, checksums
    docs/               stages.md, runbook.md, taxonomy.md
    tests/              the rules, the record tools on a made-up record, the fetcher, the update
    requirements.txt    pinned Python packages, with hashes
```

## Run the checks

```sh
pip install -r nextflow/requirements-dev.txt
VARVE_BIN=$(command -v varve) make lint test
```

See [CONTRIBUTING.md](CONTRIBUTING.md). The demo build has its own `make lint test scan`.

## License

Apache-2.0. See [LICENSE](LICENSE). One data file of the demo build is under CC BY-SA 4.0 and the
record quotes nf-core's documentation; [`showcases/nf-core-megatests/THIRD_PARTY.md`](showcases/nf-core-megatests/THIRD_PARTY.md) lists them.
