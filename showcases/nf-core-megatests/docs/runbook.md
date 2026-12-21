# Maintainers' runbook

How to rebuild, compare, check, scan and pack the record. Commands run from this folder.
Set `VARVE_BIN` to the Varve the hosted server will run: a pack must be made by the same
release that serves it.

## What you need

| Thing | Where | Why |
|---|---|---|
| `BASE_HOME` | a Varve home with the bucket and its inventory, no registered paths | sizes and file counts come from it, and it goes into the pack |
| `WORK` with `harvest/raw` | the working folder of an earlier build | to rebuild the items without the bucket |
| or an items file | `make export` of an earlier record, or `WORK/build/out/items.json` | to rebuild the record without the raw files |
| Python packages | `pip install --require-hashes -r requirements.txt` | the stages before `revise` |

None of these is in the repository: the raw cache holds the bucket's params files as they are,
and a home is hundreds of megabytes. Keep them somewhere private and durable.

## Rebuild the record without billing anyone

From an items file and a base home. About six minutes.

```sh
export VARVE_BIN=/path/to/varve
make record WORK=work ITEMS=/path/to/items.json BASE_HOME=/path/to/base-home
```

This revises the items, copies the base home, stores the totals of its listing (Varve 0.4 on), loads the items and checks the result. From
the raw cache instead, build the items first: `make items WORK=work LISTING=…`, then
`make record WORK=work BASE_HOME=…`.

## Compare with the record being served

```sh
python3 megatests/record.py /path/to/served-home reference.json     # or point VARVE_BIN at a wrapper that reads the served record
make compare WORK=work REFERENCE=reference.json
```

`compare` prints, per field, how many paths are identical, how many differ, and how many of the
differences the revisions explain. It exits 1 if any difference is unexplained. Open a copy of a
served home, never the home a server is running on.

## Change a view, a featured key or a header attribute

Edit [`data/record-settings.json`](../data/record-settings.json), then `make load check`. A view's `search` is
written in readable form; `load.py` encodes it into the address the UI stores
([conventions](../../../nextflow/docs/conventions.md#display-settings-the-ui-attributes-of-a-storage-root)).
Open every view in a browser before packing:

```sh
VARVE_HOME=work/home $VARVE_BIN ui --read-only --insecure-no-auth --no-open --listen 127.0.0.1:8121
```

Unset AWS credentials first. `--read-only` and the record's live-listing setting each keep the
server from reading the bucket.

## Add a rule

Add a rule to `megatests/revise.py` with a name, a line in its docstring and a test in
`tests/test_revise.py`. A rule must change nothing when run a second time. If it is
something a check can see, add the check to `megatests/check.py` too. Then rebuild, and `make compare` will count
the paths the rule changed.

## Pack

```sh
make manifest WORK=work          # optional: every input with its SHA-256
make pack WORK=work NAME=nf-core-2026-12-09
```

`pack` runs the checks and the scan, compacts the database, and writes
`work/pack/NAME.tar.gz` and `NAME.manifest.json`. Uploading and pinning the pack is the hosting
repository's runbook. Before uploading, confirm in the manifest: `storage.live_listing` is
`false`, the Varve version is the one the server image runs, and the counts are the expected
ones.

## Scan

```sh
python3 megatests/scan.py work/home/db work/export.json     # a record
make -C ../.. scan                                 # the committed data and documents
```

The scan prints the file and the pattern's name, never the matched text. A hit in a record means
a value slipped past the allow-list: find the key with `varve find megatests: -q 'WORD'`, fix the stage that wrote
it, rebuild. Do not edit the record by hand and pack it.

## Update to the bucket as it is now

```sh
export VARVE_BIN=/path/to/varve          # the release the server runs
make update DRY_RUN=yes WORK=work        # read the counts first; nothing is listed, fetched or written
make update LIST=yes WORK=work           # the listing, the fetch, the merge, the load, the checks
make export WORK=work                    # optional: an export to diff against the last one
make pack NO_EXPECT=yes WORK=work NAME=nf-core-$(date -u +%F)-main-<commit>-1
```

An update costs the bucket's owners one listing (about $0.03) and one GET per run or task file
that is new or changed since the last fetch; the dry run prints that plan. Keep `WORK`
afterwards: it is the starting point of the next update. `WORK/update/` holds the diff and the
merge counts of the last one.

Hand the pack to the hosted instance as any other: upload it under its new object name, pin the
stage instance to the name and SHA-256 from the pack's manifest, look at stage, then pin live.
The hosting repository's runbook has the commands. A pack is never replaced under the same name.

Paths marked `folder.state=removed` accumulate, mostly task folders, as work directories leave
the listing. Unregistering them is a decision, not part of an update:
`varve find megatests: -q 'folder.state:removed'` lists them.

## From scratch, when it is worth the bucket owners' money

A from-scratch build reads the bucket, and the requests are billed to the bucket's account: about $0.03 for
the listing and $0.21 for the files at list price. Do it only for a new snapshot, and once.

```sh
make list LIST=yes BASE_HOME=work/listing-home     # about 6,500 list requests
make plan WORK=work                                    # prints round 1's plan; no request
make fetch FETCH=yes WORK=work                         # about 170,000 small objects, each once
make record WORK=work
```

`fetch` stops before its first request if a round's plan is over its limit in
`megatests/pipeline.py`. If it stops, find out why before raising a limit. An
interrupted fetch resumes: run the same command again. Keep `WORK`.

## After a new Varve release

Rebuild the pack with the new binary: a record is at one schema version and a server refuses
another. For a new release line, add its schema to `SCHEMA_VERSIONS` in `megatests/pack.py`;
`pack` refuses a release it does not list.
Run the tests against it (`VARVE_BIN=… make test`) and open the views.
