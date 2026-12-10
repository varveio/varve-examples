"""The fetcher asks for each object once, stays inside its limits and resumes, against a local server."""
import functools
import hashlib
import http.server
import os
import subprocess
import sys
import threading

import pytest
HERE = os.path.dirname(os.path.abspath(__file__))

FETCH = os.path.join(os.path.dirname(HERE), "megatests", "harvest", "fetch.py")


def etag_of(path) -> str:
    with open(path, "rb") as handle:
        return hashlib.md5(handle.read()).hexdigest()  # noqa: S324 - an ETag, as S3 computes it for a simple upload


class Counting(http.server.SimpleHTTPRequestHandler):
    """Serves a folder as S3 does: an ETag on every object, `Range: bytes=0-N` honored. It counts requests.

    `ignore_range` answers 200 with everything; `no_etag` leaves the ETag header out.
    """

    hits: list[tuple[str, str | None]] = []
    ignore_range = False
    no_etag = False
    forbidden: set[str] = set()

    def do_GET(self):
        Counting.hits.append((self.path, self.headers.get("Range")))
        if self.path in Counting.forbidden:
            self.send_error(403)
            return
        asked = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not os.path.isfile(path):
            self.send_error(404)
            return
        with open(path, "rb") as handle:
            body = handle.read()
        part = body
        if asked and not Counting.ignore_range:
            part = body[:int(asked.split("-")[1]) + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes 0-{len(part) - 1}/{len(body)}")
        else:
            self.send_response(200)
        if not Counting.no_etag:
            self.send_header("ETag", f'"{etag_of(path)}"')
        self.send_header("Content-Length", str(len(part)))
        self.end_headers()
        self.wfile.write(part)

    def log_message(self, *_):
        pass


@pytest.fixture
def bucket(tmp_path):
    """A local folder served over HTTP in place of the bucket, with a list of the requests it got."""
    root = tmp_path / "bucket"
    (root / "a" / "pipeline_info").mkdir(parents=True)
    (root / "a" / "pipeline_info" / "trace.txt").write_text("task_id\thash\n1\tab/cdef\n")
    (root / "a" / "pipeline_info" / "report.html").write_text("<html>" + "x" * 5000 + "</html>")
    Counting.hits, Counting.ignore_range, Counting.no_etag, Counting.forbidden = [], False, False, set()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Counting, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"url": f"http://127.0.0.1:{server.server_address[1]}/", "tmp": tmp_path, "root": root}
    server.shutdown()


def fetch(bucket, jobs, *arguments):
    jobs_path = bucket["tmp"] / "jobs.tsv"
    jobs_path.write_text("".join("\t".join(map(str, job)) + "\n" for job in jobs))
    env = {**os.environ, "SHOWCASE_BUCKET_URL": bucket["url"], "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    return subprocess.run([sys.executable, "-I", FETCH, str(jobs_path), str(bucket["tmp"] / "raw"), "2", *arguments],
                          capture_output=True, text=True, env=env)


JOBS = [
    ("execution_trace", "a/pipeline_info/trace.txt", 23, ""),
    ("execution_report", "a/pipeline_info/report.html", 5013, "99"),
    ("exitcode", "a/work/.exitcode", 0, ""),
    ("command_run", "a/work/gone/.command.run", 10, ""),
]


def test_each_object_is_requested_once(bucket):
    first = fetch(bucket, JOBS)
    assert first.returncode == 0, first.stderr
    assert "plan: 3 requests, 133 bytes" in first.stderr
    assert os.path.getsize(next(str(p) for p in (bucket["tmp"] / "raw").rglob("*") if p.is_file() and p.stat().st_size == 100)) == 100
    assert sorted(Counting.hits) == [("/a/pipeline_info/report.html", "bytes=0-99"), ("/a/pipeline_info/trace.txt", None), ("/a/work/gone/.command.run", None)]
    rows = [line.split("\t") for line in (bucket["tmp"] / "raw" / "index.tsv").read_text().splitlines()]
    assert sorted((row[1], row[3]) for row in rows) == [
        ("a/pipeline_info/report.html", "ok"), ("a/pipeline_info/trace.txt", "ok"), ("a/work/.exitcode", "empty"), ("a/work/gone/.command.run", "missing")]

    second = fetch(bucket, JOBS)
    assert second.returncode == 0
    assert "0 objects to get, 4 already in the cache; plan: 0 requests" in second.stderr
    assert len(Counting.hits) == 3, "a rerun asks for nothing, not even for the object that was gone"

    ledger = (bucket["tmp"] / "raw" / "ledger.tsv").read_text().splitlines()
    assert ledger[1].split("\t")[2:8] == ["3", "133", "3", "2", "1", "0"] and ledger[2].split("\t")[4] == "0"


def test_an_object_that_changed_size_is_fetched_again(bucket):
    fetch(bucket, JOBS[:1])
    fetch(bucket, [("execution_trace", "a/pipeline_info/trace.txt", 24, "")])
    assert len(Counting.hits) == 2


def test_a_plan_over_the_limit_requests_nothing(bucket):
    over = fetch(bucket, JOBS, "--max-requests", "2")
    assert over.returncode == 3 and "nothing was requested" in over.stderr
    assert fetch(bucket, JOBS, "--max-bytes", "100").returncode == 3
    assert fetch(bucket, JOBS, "--plan").returncode == 0
    assert Counting.hits == []


def test_a_server_that_ignores_the_range_is_refused_unread(bucket):
    Counting.ignore_range = True
    result = fetch(bucket, JOBS[1:2])
    assert result.returncode == 4 and "ended in an error" in result.stderr
    assert len(Counting.hits) == 1, "a refused answer is not asked for again"
    assert not [p for p in (bucket["tmp"] / "raw").rglob("*") if p.is_file() and p.name not in ("index.tsv", "requests.log", "ledger.tsv")], "nothing of it is kept"


def test_an_object_larger_than_listed_is_not_read_past_its_plan(bucket):
    result = fetch(bucket, [("execution_trace", "a/pipeline_info/report.html", 50, "")])  # listed as 50 bytes, really 5,013
    assert result.returncode == 4
    assert "bytes_received" in (bucket["tmp"] / "raw" / "ledger.tsv").read_text().splitlines()[0]
    assert (bucket["tmp"] / "raw" / "ledger.tsv").read_text().splitlines()[1].split("\t")[-1] == "0"


def test_a_refusal_of_access_is_an_error_not_a_missing_object(bucket):
    Counting.forbidden = {"/a/pipeline_info/trace.txt"}
    result = fetch(bucket, JOBS[:1])
    assert result.returncode == 4 and len(Counting.hits) == 1
    assert (bucket["tmp"] / "raw" / "index.tsv").read_text().split("\t")[3] == "error"


def test_two_ranges_of_one_object_are_kept_apart(bucket):
    first = ("multiqc_data_json", "a/pipeline_info/report.html", 5013, "99")
    second = ("multiqc_data_json_head", "a/pipeline_info/report.html", 5013, "9")
    assert fetch(bucket, [first]).returncode == 0 and fetch(bucket, [second]).returncode == 0
    rows = [line.split("\t") for line in (bucket["tmp"] / "raw" / "index.tsv").read_text().splitlines()]
    sizes = sorted(os.path.getsize(bucket["tmp"] / "raw" / row[2]) for row in rows)
    assert sizes == [10, 100] and rows[0][2] != rows[1][2], "the second read did not overwrite the first"
    assert fetch(bucket, [first, second]).returncode == 0 and len(Counting.hits) == 2


REPORT = "a/pipeline_info/report.html"


def report_job(bucket):
    return ("execution_report", REPORT, 5013, "", etag_of(bucket["root"] / REPORT))


def cached_bytes(bucket) -> bytes:
    rows = [line.split("\t") for line in (bucket["tmp"] / "raw" / "index.tsv").read_text().splitlines()]
    return (bucket["tmp"] / "raw" / rows[-1][2]).read_bytes()


def test_an_object_replaced_at_the_same_size_is_fetched_again(bucket):
    """A failed run's report is replaced by a passed run's of the same length: same key, same size, another ETag."""
    (bucket["root"] / REPORT).write_text("<html>" + "failed " * 714 + "ab</html>")
    assert fetch(bucket, [report_job(bucket)]).returncode == 0 and b"failed" in cached_bytes(bucket)
    (bucket["root"] / REPORT).write_text("<html>" + "passed " * 714 + "ab</html>")
    again = fetch(bucket, [report_job(bucket)])
    assert again.returncode == 0, again.stderr
    assert len(Counting.hits) == 2, "the listing names another object under the same key and size"
    assert b"passed" in cached_bytes(bucket) and b"failed" not in cached_bytes(bucket)
    assert fetch(bucket, [report_job(bucket)]).returncode == 0 and len(Counting.hits) == 2, "and that one is asked for once"


def test_a_row_without_an_etag_is_kept_unless_the_diff_says_the_key_changed(bucket):
    job = report_job(bucket)
    assert fetch(bucket, [job]).returncode == 0
    index = bucket["tmp"] / "raw" / "index.tsv"
    index.write_text("".join("\t".join(line.split("\t")[:9]) + "\n" for line in index.read_text().splitlines()))  # as an earlier fetcher wrote it
    assert fetch(bucket, [job]).returncode == 0 and len(Counting.hits) == 1, "nothing says it changed: it is not asked for again"
    changed = bucket["tmp"] / "changed.txt"
    changed.write_text(REPORT + "\n")
    assert fetch(bucket, [job], "--changed", str(changed)).returncode == 0 and len(Counting.hits) == 2
    assert fetch(bucket, [job], "--changed", str(changed)).returncode == 0 and len(Counting.hits) == 2, "the fresh row carries its ETag"


def test_an_object_replaced_since_the_listing_is_not_kept(bucket):
    job = ("execution_report", REPORT, 5013, "", "0" * 32)  # the listing's ETag is not the one the bucket answers with
    result = fetch(bucket, [job])
    assert result.returncode == 0 and "1 replaced" in result.stderr, result.stderr
    assert (bucket["tmp"] / "raw" / "index.tsv").read_text().split("\t")[3] == "replaced"
    assert not [p for p in (bucket["tmp"] / "raw").rglob("*") if p.is_file() and p.name not in ("index.tsv", "requests.log", "ledger.tsv")]
    assert fetch(bucket, [job]).returncode == 0 and len(Counting.hits) == 1


def test_an_answer_without_an_etag_cannot_stand_for_a_listed_object(bucket):
    Counting.no_etag = True
    assert fetch(bucket, [report_job(bucket)]).returncode == 4
