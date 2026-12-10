#!/usr/bin/env python3
"""Copy only Nextflow's run files from an S3 prefix to a local folder.

    fetch_run_files.py s3://BUCKET/PREFIX/ DEST [--info-dir NAME] [--print] [aws flags, such as --profile lab]

It is `aws s3 sync` with filters on file names: everything is excluded, then the files under a
pipeline_info/ folder whose names look like Nextflow's reports, traces, params and software
versions are included. A data file is copied only if someone gave it such a name in such a
folder. --print shows the command, quoted for a shell, and runs nothing.
The listing and the downloads are requests on your bucket, billed to its owner: a list request
per 1,000 objects under the prefix, plus one GET per file kept. Running it again downloads only
what changed, because it runs `aws s3 sync`, so it needs the AWS CLI and your usual credentials.
`aws s3 sync` copies a file again when its size differs or the object is newer than the local
copy, whose time it sets to the object's. So a report replaced by one of the same length is
copied again, as long as nothing else has touched the local file since: sync compares times, not
contents. The flags that would turn that off (--size-only, --exact-timestamps) are not passed on.

Then: register_runs.py DEST STORAGE:PREFIX/
Exit status: 0 done, 2 bad arguments or no AWS CLI, otherwise the AWS CLI's.
"""
from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys

#: File name patterns of the run files, as `aws s3 sync --include` takes them.
PATTERNS = ("*report*.html", "*trace*.txt", "*trace*.tsv", "params*.json", "*version*.yml", "*version*.yaml")


#: The aws flags passed through. None of them changes which files the filters select.
AWS_FLAGS = {"--profile", "--region", "--endpoint-url", "--no-sign-request", "--request-payer", "--dryrun", "--no-progress", "--ca-bundle", "--cli-read-timeout"}


def sync_command(source: str, destination: str, info_dir: str = "pipeline_info", extra: list[str] | None = None) -> list[str]:
    """The `aws s3 sync` command that copies only run files: everything excluded, then each pattern included at any depth."""
    command = ["aws", "s3", "sync", source, destination, "--only-show-errors", "--exclude", "*"]
    for pattern in PATTERNS:
        command += ["--include", f"*/{info_dir}/{pattern}", "--include", f"{info_dir}/{pattern}"]
    return command + list(extra or [])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], usage="fetch_run_files.py s3://BUCKET/PREFIX/ DEST [--info-dir NAME] [--print] [aws flags]")
    parser.add_argument("source", metavar="s3://BUCKET/PREFIX/")
    parser.add_argument("destination", metavar="DEST")
    parser.add_argument("--info-dir", default="pipeline_info", metavar="NAME", help="name of the folder Nextflow's run files are in (default: pipeline_info)")
    parser.add_argument("--print", action="store_true", dest="show", help="print the aws command and run nothing")
    try:
        args, aws_flags = parser.parse_known_args(argv)  # flags this script does not know go to aws, such as --profile lab
    except SystemExit as stop:
        return 2 if stop.code else 0
    if not args.source.startswith("s3://"):
        print("error: the source must be an s3:// address", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[A-Za-z0-9._-]+", args.info_dir):
        print("error: --info-dir is one folder name: letters, digits, '.', '_' and '-'", file=sys.stderr)
        return 2
    extra = [flag for flag in aws_flags if flag != "--"]
    refused = [flag for flag in extra if flag.startswith("--") and flag.split("=", 1)[0] not in AWS_FLAGS]
    if refused:
        print(f"error: {refused[0]} is not passed on to aws: it could change which files are copied. Allowed: {', '.join(sorted(AWS_FLAGS))}", file=sys.stderr)
        return 2
    command = sync_command(args.source, args.destination, args.info_dir, extra)
    if args.show:
        print(shlex.join(command))  # quoted: pasted into a shell, the patterns must not expand
        return 0
    if not shutil.which("aws"):
        print("error: the AWS CLI (aws) is not on PATH", file=sys.stderr)
        return 2
    status = subprocess.run(command, check=False).returncode
    if status == 0:
        count = sum(len(files) for _, _, files in os.walk(args.destination))
        print(f"{count} files under {args.destination}", file=sys.stderr)
        print(f"the params files there can hold credentials: keep {args.destination} private and delete it when done", file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main())
