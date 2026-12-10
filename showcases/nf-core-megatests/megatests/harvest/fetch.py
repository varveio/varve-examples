"""Anonymous, resumable, bounded downloader for the bucket's run metadata files.

Usage: python3 -I fetch.py JOBS_TSV RAW_DIR [THREADS] [--label NAME] [--max-requests N] [--max-bytes N] [--changed FILE] [--plan]

JOBS_TSV  kind<TAB>key<TAB>size<TAB>range[<TAB>etag]. range is '' for the whole object, 'N' for
          the first N+1 bytes, '-N' for the last N bytes. size and etag are the object's in the
          listing.
RAW_DIR   the cache. index.tsv has one row per object ever asked for: kind, key, relpath, status,
          http, nbytes, attempts, listed size, range, etag. requests.log has one line per HTTP
          request. ledger.tsv has one line per run of this script: what it planned and what it did.

An object is the one the listing names when its key, size and ETag are the listing's. A report
can be replaced by another of the same length, so the size alone does not say so:
- With an ETag in the job, the answer's ETag must equal it. If the bucket answers with another,
  the object was replaced since the listing: nothing of it is kept and the row says `replaced`.
  An answer without an ETag is an error.
- A cached row is reused only for the same size and ETag. A row an earlier fetcher wrote has no
  ETag: it is reused for the same size, unless the key is in --changed FILE, the keys a diff of
  two listings marks changed (listing_diff.py --changed-keys).

Every request is billed to the bucket's owner, so the script is built to make each one once:
- A byte range of an object already in index.tsv (ok, empty, missing or replaced) that is the
  object the listing names is never asked for again, and bytes are stored by key and range, so
  two ranges of one object never overwrite each other. Each completion is written to index.tsv at once: an interrupted
  run does not repeat what it finished. A rerun after a failure asks only for what is left.
- Before the first request it prints the plan (objects, requests, bytes, by kind) and stops if
  the plan is over --max-requests or --max-bytes. --plan prints it and makes no request.
- Objects listed with size 0 are recorded as empty without a request.
- A ranged read must be answered with 206 and the range asked for; a 200 with the whole object
  is refused unread. No answer is read past the bytes planned for it: an overrun stops that
  object as an error.
- A failed request is retried up to 5 times, waiting 1.5 s longer each time, while the run's
  request budget lasts (--max-requests, else twice the plan). 404 is final: the object is gone.
  403 is an error: access was refused.
- The exit status is 4 when any object ended in an error, so a stage cannot go on as if it had
  everything.
Downloaded bytes are data only; nothing is executed.

SHOWCASE_BUCKET_URL overrides the bucket's address (the tests point it at a local server).
"""
import argparse
import collections
import concurrent.futures as cf
import hashlib
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("SHOWCASE_BUCKET_URL", "https://nf-core-awsmegatests.s3.eu-west-1.amazonaws.com/")
FINAL = ("ok", "empty", "missing", "replaced")
MAX_THREADS = 16  # what the first build used; more would only hurry the bucket

parser = argparse.ArgumentParser(usage=__doc__.split("\n\n")[1])
parser.add_argument("jobs")
parser.add_argument("raw")
parser.add_argument("threads", nargs="?", type=int, default=8)
parser.add_argument("--label", default=None)
parser.add_argument("--max-requests", type=int, default=None)
parser.add_argument("--max-bytes", type=int, default=None)
parser.add_argument("--changed", help="a file of keys that changed between two listings, one per line")
parser.add_argument("--plan", action="store_true")
args = parser.parse_args()
raw, threads = args.raw, max(1, min(args.threads, MAX_THREADS))
label = args.label or os.path.basename(args.jobs)
os.makedirs(raw, exist_ok=True)


def planned_bytes(size, rng):
    if rng.startswith("-"):
        return min(size, int(rng[1:]))
    return min(size, int(rng) + 1) if rng else size


changed = set()
if args.changed:
    with open(args.changed) as handle:
        changed = {line.rstrip("\n") for line in handle}

# What the cache already holds: (key, range) -> (listed size, ETag) of its last final row. Rows
# written before the size and range columns existed match any size and range; rows written before
# the ETag column have none.
done, done_any = {}, set()
idx_path = os.path.join(raw, "index.tsv")
if os.path.exists(idx_path):
    for line in open(idx_path):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 4 and p[3] in FINAL:
            if len(p) >= 9:
                done[(p[1], p[8])] = (p[7], p[9] if len(p) >= 10 else "")
            else:
                done_any.add(p[1])

jobs, seen, cached = [], set(), 0
for line in open(args.jobs):
    p = line.rstrip("\n").split("\t")
    if len(p) < 4 or (p[1], p[3]) in seen:
        continue
    seen.add((p[1], p[3]))
    kind, key, size, rng, etag = p[0], p[1], int(p[2] or 0), p[3], (p[4].strip('"') if len(p) > 4 else "")
    had_size, had_etag = done.get((key, rng), (None, None))
    if key in done_any:
        same = key not in changed
    elif had_size != str(size):
        same = False
    elif had_etag and etag:
        same = had_etag == etag
    else:  # one of the two has no ETag to compare: only a diff can say the object changed
        same = key not in changed
    if same:
        cached += 1
        continue
    jobs.append((kind, key, size, rng, etag))

by_kind = collections.Counter()
bytes_by_kind = collections.Counter()
for kind, _, size, rng, _ in jobs:
    if size:
        by_kind[kind] += 1
        bytes_by_kind[kind] += planned_bytes(size, rng)
requests, nbytes = sum(by_kind.values()), sum(bytes_by_kind.values())
print(f"fetch {label}: {len(jobs)} objects to get, {cached} already in the cache; plan: {requests} requests, {nbytes} bytes", file=sys.stderr)
for kind, n in by_kind.most_common():
    print(f"  {n:>8} requests {bytes_by_kind[kind]:>14} bytes  {kind}", file=sys.stderr)
over = (args.max_requests is not None and requests > args.max_requests) or (args.max_bytes is not None and nbytes > args.max_bytes)
if over:
    print(f"fetch {label}: the plan is over the limit ({args.max_requests} requests, {args.max_bytes} bytes); nothing was requested", file=sys.stderr)
    sys.exit(3)
if args.plan:
    sys.exit(0)

lock = threading.Lock()
idx = open(idx_path, "a")
reqlog = open(os.path.join(raw, "requests.log"), "a")
opener = urllib.request.build_opener()
made = collections.Counter()
got = [0]


budget = [args.max_requests if args.max_requests is not None else max(requests * 2, 10)]


class Refused(Exception):
    """An answer that must not be read: the wrong status for a ranged read, or more bytes than planned."""


def read_bounded(response, rng, limit):
    """Read an answer, never past `limit` bytes. A ranged read must be a 206 for the range asked."""
    if rng and response.status != 206:
        raise Refused(f"status {response.status} for a ranged read")
    if rng and not rng.startswith("-") and not (response.headers.get("Content-Range") or "").startswith("bytes 0-"):
        raise Refused("the range answered is not the range asked for")
    data = response.read(limit + 1)
    if len(data) > limit:
        raise Refused(f"more than the {limit} bytes planned")
    return data


def get(job):
    kind, key, size, rng, etag = job
    h = hashlib.sha1(f"{key}\0{rng}".encode()).hexdigest()
    rel = f"{h[:2]}/{h}"
    if size == 0:
        return kind, key, rel, "empty", 0, 0, 0, size, rng, etag
    req = urllib.request.Request(BASE + urllib.parse.quote(key, safe="/"))
    if rng.startswith("-"):
        req.add_header("Range", f"bytes={rng}")  # suffix range: last N bytes
    elif rng:
        req.add_header("Range", f"bytes=0-{rng}")
    limit = planned_bytes(size, rng)
    status, code, data, attempts, answered = "error", 0, b"", 0, ""
    for attempt in range(5):
        with lock:
            if budget[0] <= 0:
                status = "error"
                break
            budget[0] -= 1
        attempts += 1
        final, replaced = False, False
        try:
            with opener.open(req, timeout=90) as r:
                code = r.status
                answered = (r.headers.get("ETag") or "").strip('"')
                if etag and not answered:
                    raise Refused("no ETag in the answer to compare with the listing's")
                if etag and answered != etag:
                    replaced = True  # another object than the listing names: its bytes are not read
                else:
                    data = read_bounded(r, rng, limit)
            status = "replaced" if replaced else "ok"
        except urllib.error.HTTPError as e:
            code = e.code
            status = "missing" if e.code == 404 else "error"
            final = e.code in (401, 403, 404)
        except Refused:
            status, data, final = "error", b"", True  # asking again would only download it again
        except Exception:  # noqa: BLE001
            status, code = "error", -1
        with lock:
            reqlog.write(f"{time.time():.0f}\t{code}\t{len(data)}\t{key}\n")
            made[status] += 1
            got[0] += len(data)
        if status in ("ok", "replaced") or final:
            break
        time.sleep(1.5 * (attempt + 1))
    if status == "ok":
        path = os.path.join(raw, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)
    return kind, key, rel, status, code, len(data), attempts, size, rng, (answered if status == "ok" else etag)


n = 0
unfinished = [0]
t0 = time.time()
try:
    with cf.ThreadPoolExecutor(threads) as pool:
        for res in pool.map(get, jobs, chunksize=16):
            with lock:
                idx.write("\t".join(map(str, res)) + "\n")
                idx.flush()  # a finished object is on record before the next one starts
                unfinished[0] += res[3] == "error"
            n += 1
            if n % 2000 == 0:
                idx.flush()
                reqlog.flush()
                print(f"{n}/{len(jobs)} {time.time()-t0:.0f}s", file=sys.stderr)
finally:
    idx.close()
    reqlog.close()
    with open(os.path.join(raw, "ledger.tsv"), "a") as ledger:
        if ledger.tell() == 0:
            ledger.write("finished_utc\tlabel\tplanned_requests\tplanned_bytes\trequests_made\tok\tmissing\terror\tbytes_received\n")
        ledger.write("\t".join(map(str, [time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), label, requests, nbytes,
                                         sum(made.values()), made["ok"], made["missing"], made["error"], got[0]])) + "\n")
print(f"fetch {label}: done, {sum(made.values())} requests ({made['ok']} ok, {made['missing']} gone, {made['replaced']} replaced since the listing, "
      f"{made['error']} failed), {got[0]} bytes", file=sys.stderr)
if unfinished[0]:
    print(f"fetch {label}: {unfinished[0]} objects ended in an error and are not in the cache; run again, or find out why", file=sys.stderr)
    sys.exit(4)
