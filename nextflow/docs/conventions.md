# Conventions: keys, values and display settings

Varve has no Nextflow code and no schema for run facts. The scripts here write ordinary tags and
attributes, and a few naming conventions make the Varve UI show them well. This page lists the
conventions the scripts follow, which Varve release reads each, and the display settings a storage
can carry. It applies to `register_runs.py`, whose own keys are listed in the [README](../README.md#how-the-facts-map-to-varve), and to the nf-core megatests showcase.

## Tags or attributes

| | A tag | An attribute |
|---|---|---|
| Holds | text | text, a number or true/false |
| Applies to | the path and every registered path below it, until a nearer path sets the key again | the one path it is set on |
| Totals | a group by the tag adds the bytes of every path that has the value, set or inherited | none by group; a list can filter and sort by it |
| Use it for | what is true of the folder and everything below it: pipeline, release, kind of data | one fact about one folder: a run's outcome, its failure class, a duration, a directory |

A tag flows down, and a total by tag adds the bytes of everything it reaches. Set a tag only where
it is true of everything below. A fact of a folder's latest run is not: a tag `failed` on a
results folder would reach every output folder under it and the total would read "failed, 12
TiB". So the outcome, the failure class, the Nextflow version and the parameters of a run are
attributes, in `register_runs.py` and in the showcase, whose check fails a build that has one of
them as a tag. A list of failed runs filters on the attribute: `@nextflow.latest-status:failed`.

## Key names

A key is lowercase letters, digits, `.`, `_` and `-`, starting with a letter or digit. `varve.`
is reserved for Varve and `ui.` for the display settings below. The scripts use a namespace
before the first dot.

| Namespace | Holds | Examples |
|---|---|---|
| `nextflow.` | facts from Nextflow's own run files | `nextflow.run-name`, `nextflow.duration-s`, `nextflow.cpu-hours`, `nextflow.work-dir` |
| `error.` | what the latest recorded run's report says of its failure | `error.process`, `error.message`, `error.task-dir`, `error.exit-code` |
| `params.` | allow-listed run parameters | `params.genome`, `params.input` |
| `task.` | one task folder in a work directory (showcase) | `task.exit-code`, `task.peak-rss-bytes`, `task.realtime-s` |
| `nf-core.`, `data.`, `written.` | the showcase's joins to nf-co.re and the listing | `nf-core.release`, `data.genome`, `written.year` |
| `description.` | where a description's words come from | `description.source`, `description.digest` |

### Suffixes the UI reads

The last part of a key, after the last `-`, says what a number is. The value is stored as a
plain number in that unit.

| Suffix | Value is | Shown as | Totals as |
|---|---|---|---|
| `-bytes` | bytes | `1.3 GiB` | sum (`peak` or `max` in the name: greatest) |
| `-s` | seconds | `19h 13m` | sum |
| `-ms` | milliseconds | `412 ms` | sum |
| `-hours`, `-h` | hours | `162.9 h` | sum |
| `-pct` | a percentage | `93.5%` | average |
| `-usd` | US dollars | `$12.40` | sum |
| `-count`, or a leading plural such as `tasks-failed`, `runs-recorded` | a count | `1,204` | sum |
| `-dir`, `-folder`, `-path`, `-file` | a place in storage | a link, where it resolves | — |

The two directory keys of a run take one form each place they are written. `register_runs.py`
writes the address Nextflow printed, ending with `/` (`s3://bucket/work/x/`). The showcase, whose
record holds one storage, writes the path within that storage (`work/x/`). Both resolve to a link.

Other value shapes: an RFC 3339 string (`2025-12-05T18:27:06Z`) is shown as a time, an `http` or
`https` address as an external link, and a storage address (`s3://bucket/prefix`) or a path of
the same storage as a link to that folder when the record has the storage.

These are naming conventions, not a schema. A key that follows none shows its value as it is,
and every Varve release stores and prints the values the same way.

### What each Varve release shows

| | v0.1.0 (released) | The next release |
|---|---|---|
| Tags and attributes stored, shown by `varve show`, in JSON and in the UI | yes | yes |
| `varve find --tag KEY=VALUE`, `--group-by KEY` (tags only) | yes | yes |
| Durations, sizes and hours formatted by key suffix | no: the plain number | yes |
| `nextflow.work-dir` and `error.task-dir` shown as links | no: the plain text | yes |
| The query language, which filters by attribute (`varve find -q '@nextflow.latest-status:failed'`, the UI's query bar) | no | yes |
| Sorting a list by an attribute, attribute columns | no | yes |
| Saved views, featured tag keys, header attributes (`ui.*`) | stored as ordinary attributes of the root | yes |

Nothing has to be rewritten on upgrade: the same record gains the display.

## Descriptions and who wrote them

Every description a script writes has `description.source`:

| Value | The words are |
|---|---|
| `facts` | a fixed sentence filled with facts read from files or the listing |
| `nf-core-docs` | quoted and trimmed from a pipeline release's output documentation (showcase) |
| `nf-core-catalog` | nf-co.re's description of a pipeline or module, with facts added (showcase) |
| `ai-review` | written by an AI agent that reviewed the folder's file names (showcase, folders outside the usual layout) |
| `hand-written` | written by a person |

A rerun must not overwrite a person's correction. `register_runs.py` stores a fingerprint of the
text it wrote in `description.digest`; if the recorded description no longer matches it, the
script leaves the description alone and still updates the facts. The showcase's `load.py` does the
same by comparing with the items of its previous load.

## Display settings: the `ui.*` attributes of a storage root

A storage's display settings are attributes on its root path (`STORAGE:`), so they travel with the
record and can be written from the CLI. The UI of the next release reads them. Any release
lists them as ordinary attributes of the root. Each value is a JSON document stored as a string.

### `ui.view.<slug>`: a saved view

```json
{"title": "Largest results folders after a failed run",
 "question": "Which results folders are largest after a failed latest run?",
 "answer": "535 results folders · largest: genomeassembler 1.1 TiB",
 "note": "Results folders whose latest recorded run failed. The size is everything now in the folder, whichever run put it there.",
 "order": 9,
 "query": "view=paths&q=%40nextflow.latest-status%3Afailed&sort=-size&cols=t%3Anf-core.pipeline%2Ca%3Anextflow.failure"}
```

| Member | Required | Meaning |
|---|---|---|
| `title` | yes | the card's and menu entry's name |
| `query` | yes | the storage page's address after the `?`, URL-encoded, without the `?`; at most 8,192 bytes |
| `note` | no | one line the UI shows on the opened view |
| `order` | no | a number; views sort by it, then by title |
| `question` | no | the view put as a question |
| `answer` | no | one line of plain text shown with the question. It is a figure, so compute it from the record when you write the view. The showcase's `load.py` does, and its check fails when a stored answer no longer matches the record |

A build that does not know a member ignores it.

The slug is lowercase letters, digits, `.`, `_` and `-`. A value the UI cannot read as a view is
left out without an error, so check what you write. The parameters of `query`:

| Parameter | Value | Example |
|---|---|---|
| `view` | `paths` (registered paths), `files`, `overview` | `view=paths` |
| `q` | a query: conditions separated by spaces, all of which must hold. `KEY:VALUE` a tag, set or inherited; `direct:KEY:VALUE` a tag set on the path; `@KEY:VALUE` an attribute; `KEY:*` present; `>`, `>=`, `<`, `<=`, `low..high`; `-COND` not; `a,b` either | `q=folder.kind:task @task.peak-rss-bytes:>8GiB` |
| `sort` | a built-in (`path`, `size`, `files`, `modified`, `registered`, `refreshed`), a tag key, or `@KEY` for an attribute; a leading `-` for descending | `sort=-@nextflow.cpu-hours` |
| `cols` | extra columns, comma-separated: `t:KEY` a tag, `a:KEY` an attribute | `cols=t:nf-core.pipeline,a:error.process` |
| `group` | `t:KEY`: group the matches by a tag's values. Attributes do not group | `group=t:nf-core.pipeline` |
| `across` | `t:KEY`: a second tag across the columns; needs `group` | `across=t:area` |
| `measure` | what a group shows: `size`, `files`, `cost`, `paths`, or `a:KEY:sum`, `:avg`, `:max`, `:min` | `measure=paths` |
| `nest` | `1`: registered paths level by level | |

The same query runs in a terminal: `varve find STORAGE: -q 'folder.kind:task @task.peak-rss-bytes:>8GiB'`.

### `ui.featured-tags` and `ui.header-attributes`

```json
["nf-core.pipeline", "area", "data.kind"]
```

Each is a JSON array of keys, as a string. `ui.featured-tags` lists the tag keys shown first
wherever keys are listed, in this order. Feature only keys whose totals mean something: a tag
that is true of everything below the path that sets it. `ui.header-attributes` lists the attributes that lead a
path's record. A key that no path carries is skipped.

### Writing them

```sh
varve edit lab: --no-refresh \
  --attr 'ui.featured-tags=["nf-core.pipeline","nf-core.release"]' \
  --attr 'ui.view.failed={"title":"Failed runs","query":"view=paths&q=%40nextflow.latest-status%3Afailed&sort=-size"}'
```

The showcase keeps its views in `showcases/nf-core-megatests/data/record-settings.json` in readable form and
`load.py` encodes them.
