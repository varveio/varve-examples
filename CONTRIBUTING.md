# Contributing

Each example is a folder of scripts with its own README, tests and, where it reads someone
else's storage, a statement of what it read and what that cost the owner.

## Checks

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r nextflow/requirements-dev.txt
make lint test                                   # the Nextflow example

pip install --require-hashes -r showcases/nf-core-megatests/requirements.txt
make -C showcases/nf-core-megatests lint test scan   # the build behind the hosted demo
```

Set `VARVE_BIN` to a varve binary to run the end-to-end tests too. They write a Varve record in
a temporary folder, with no credentials and a proxy that refuses every connection, so no test
can reach a cloud. CI runs both sets with the released Varve named in `.github/workflows/ci.yml`.
`scan` reads every tracked file for the patterns of a credential or a private path.

## Rules

- **Other people's buckets cost them money.** A script that reads storage it does not own asks
  for each object once, keeps what it gets, prints its plan before the first request and stops
  if the plan is over a stated limit. Say in the README what was read and what it cost.
- **Never commit fetched files, a working folder or a record.** Fixtures are made up or scrubbed.
  Parameter files in particular hold credentials: import values by allow-list only.
- **Facts, not guesses.** A description states what a file or a listing says. An inferred fact
  says so. Do not call storage waste, or safe to delete.
- **Same input, same output.** Sort what you write, take no value from the clock or the locale,
  and pin the tools.
- Keep the scripts small and standard-library first. Agree on a new dependency before adding it.
- Commit by explicit path, with a plain message that says what changed and why.

## Layout

The top-level README has the tree. An example to copy stands alone in its folder: standard
library only, its own tests, no reference into a showcase. A showcase is the build of one
record for one public dataset; it may use an example's code, never the other way round.
