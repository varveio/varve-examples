# Third-party material

What in this folder, and in the record it builds, comes from someone else.

| Material | Where | Source | License | Changes |
|---|---|---|---|---|
| EDAM ids and labels | `data/edam-format-labels.csv`, committed | [EDAM ontology](https://edamontology.org), `EDAM.tsv` (https://edamontology.org/EDAM.tsv), read December 2026; by the EDAM developers | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) | Four columns kept (id, label, file extension, obsolete), one row per term. The file stays under CC BY-SA 4.0; this repository's Apache-2.0 license does not apply to it |
| Pipeline and module catalog | not committed; downloaded by `fetch` into the working folder; quoted in descriptions marked `nf-core-catalog` | `https://nf-co.re/pipelines.json`, `https://nf-co.re/components.json`, read 9 December 2026; by the nf-core community | MIT (nf-core/website, nf-core/modules) | One-sentence descriptions quoted, with facts from the runs added |
| Output documentation | not committed; one page per pipeline release, downloaded by `fetch`; quoted in descriptions marked `nf-core-docs` | `https://nf-co.re/<pipeline>/<version>/docs/output`, read 9 December 2026; by each pipeline's authors | MIT (each nf-core pipeline repository) | Up to two sentences per output folder, trimmed, with the docs version named |
| Listing of the bucket, run and task files | not committed | `s3://nf-core-awsmegatests`, a public bucket of the nf-core community | the bucket's public terms | Facts extracted: names, sizes, dates; run and task metadata; header fields of some data files |
| Folder review | `data/reviewed-folders.json`, committed | written for this build by an AI agent from the bucket's file names, then edited | Apache-2.0, as this repository | Guesses about purpose and ownership removed |

The made-up bucket and report files under `nextflow/tests/fixtures` and `tests/fixtures` were
written for the tests and are in the shape of Nextflow's files; they are not copies of anyone's.
