#!/usr/bin/env python3
"""Scan files for secrets and private details before they are published.

    scan.py [--allow FILE] PATH [PATH...]

Each PATH is a file or a folder (read recursively). Text and binary files are both scanned, so
a SQLite record is covered as well as JSON. The scan prints where a pattern matched and which
pattern, never the matched text, and exits 1 on any match and 2 if a path does not exist.
It finds the patterns listed below and nothing else: it is a check, not a proof of absence.
--allow names a file of expected hits (file, pattern, count): made-up look-alikes in tests and
the files that spell the patterns. A hit with another count, or a listed file that is gone, fails.

The bucket's params files held webhook addresses, which is why the build copies parameter
values only from an allow-list. This scan is the second check: it reads what the build wrote.
"""
from __future__ import annotations

import os
import re
import sys

#: name -> pattern over bytes. Each names a credential or a private detail, not a public fact.
PATTERNS: dict[str, re.Pattern[bytes]] = {
    "slack-webhook": re.compile(rb"hooks\.slack\.com/", re.I),
    "other-webhook": re.compile(rb"discord(?:app)?\.com/api/webhooks/|webhook\.office\.com/|outlook\.office\.com/webhook", re.I),
    "webhook-field": re.compile(rb"hook_url", re.I),
    "slack-token": re.compile(rb"xox[abeoprs]-[0-9A-Za-z-]{10,}"),
    "aws-access-key": re.compile(rb"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])"),
    "aws-signed-url": re.compile(rb"X-Amz-(?:Signature|Credential|Security-Token)=", re.I),
    "github-token": re.compile(rb"gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,}"),
    "private-key": re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "bearer-token": re.compile(rb"[Bb]earer [A-Za-z0-9_\-.=]{20,}"),
    "jwt": re.compile(rb"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "seqera-token": re.compile(rb"TOWER_ACCESS_TOKEN|tw_[A-Za-z0-9]{30,}"),
    "token-in-url": re.compile(rb"[?&](?:access_token|api[_-]?key|token|sig|signature)=[A-Za-z0-9%_\-.]{8,}", re.I),
    "password-in-url": re.compile(rb"[a-z][a-z0-9+.-]*://[^/\s:@\"']{1,64}:[^/\s:@\"']{1,64}@[a-z0-9.-]+", re.I),
    "platform-api-address": re.compile(rb"//api\.cloud\.seqera\.io/|//api\.tower\.nf/|//tower\.nf/api/", re.I),
    "local-home-path": re.compile(rb"(?<![A-Za-z0-9.])(?:/(?:home|Users)/[A-Za-z0-9._-]+/|/workspaces/|/root/\.|/tmp/[A-Za-z]+-[0-9]+/)"),
    "tailnet-host": re.compile(rb"[a-z0-9-]+\.ts\.net"),
}

#: The patterns that mark a value as a credential. The build refuses to write a value one of
#: these matches (items/build_items.py), so the build and the scan use one list.
CREDENTIALS = ("slack-webhook", "other-webhook", "webhook-field", "slack-token", "aws-access-key", "aws-signed-url", "github-token",
               "private-key", "bearer-token", "jwt", "seqera-token", "token-in-url", "password-in-url")


def is_credential(text: str) -> bool:
    """Whether a text matches one of the credential patterns."""
    data = text.encode("utf-8", "replace")
    return any(PATTERNS[name].search(data) for name in CREDENTIALS)


#: Folders never read: version control, caches, virtual environments.
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".ruff_cache"}

CHUNK = 1 << 24
OVERLAP = 1 << 16  # longer than any match a pattern can make across a seam


def scan_file(path: str, patterns: dict[str, re.Pattern[bytes]] = PATTERNS) -> dict[str, int]:
    """Count the matches of each pattern in one file, read in chunks that overlap so none is missed at a seam."""
    counts: dict[str, int] = {}
    seen: set[tuple[str, int]] = set()
    offset = 0
    with open(path, "rb") as handle:
        tail = b""
        while True:
            block = handle.read(CHUNK)
            if not block:
                break
            data = tail + block
            base = offset - len(tail)
            for name, pattern in patterns.items():
                for match in pattern.finditer(data):
                    key = (name, base + match.start())
                    if key not in seen:
                        seen.add(key)
                        counts[name] = counts.get(name, 0) + 1
            tail = data[-OVERLAP:]  # matches wholly inside the tail are found again and dropped by `seen`
            offset += len(block)
    return counts


def files_under(paths: list[str]):
    for path in paths:
        if os.path.isfile(path):
            yield path
            continue
        for current, names, files in os.walk(path):
            names[:] = sorted(name for name in names if name not in SKIP_DIRS)
            for name in sorted(files):
                yield os.path.join(current, name)


def scan(paths: list[str], patterns: dict[str, re.Pattern[bytes]] = PATTERNS) -> list[tuple[str, str, int]]:
    """Every (file, pattern name, matches) under the paths."""
    hits = []
    for path in files_under(paths):
        for name, count in sorted(scan_file(path, patterns).items()):
            hits.append((path, name, count))
    return hits


def load_allowed(path: str) -> dict[tuple[str, str], int]:
    """The expected hits: lines of `file<TAB>pattern<TAB>count`, for look-alikes kept on purpose."""
    allowed = {}
    with open(path) as handle:
        for line in handle:
            if line.strip() and not line.startswith("#"):
                name, pattern, count = line.rstrip("\n").split("\t")
                allowed[(name, pattern)] = int(count)
    return allowed


def main() -> int:
    arguments = sys.argv[1:]
    allowed: dict[tuple[str, str], int] = {}
    if "--allow" in arguments:
        index = arguments.index("--allow")
        allowed = load_allowed(arguments[index + 1])
        del arguments[index:index + 2]
    if not arguments:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    missing = [path for path in arguments if not os.path.exists(path)]
    if missing:
        print(f"scan: error: no such file or folder: {missing[0]}", file=sys.stderr)
        return 2
    files = sum(1 for _ in files_under(arguments))
    hits = [(path, name, count) for path, name, count in scan(arguments) if allowed.get((path, name)) != count]
    stale = [key for key in allowed if not any(path == key[0] for path in files_under(arguments))]
    for path, name, count in hits:
        print(f"scan: {path}: {name} ({count})")
    for name, pattern in stale:
        print(f"scan: {name}: listed in the allow file for {pattern}, and not among the files scanned")
    print(f"scan: {files} files, {len(PATTERNS)} patterns, {len(hits)} hits" + (f", {len(allowed)} expected look-alikes" if allowed else ""), file=sys.stderr)
    return 1 if hits or stale else 0


if __name__ == "__main__":
    sys.exit(main())
