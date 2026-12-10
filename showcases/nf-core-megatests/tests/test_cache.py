"""The parsers read a cached object only if it is the object the listing names: same key, size and ETag."""
import hashlib
import os
import subprocess
import sys

import pytest

duckdb = pytest.importorskip("duckdb")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "megatests", "harvest"))
import raw_files  # noqa: E402
LISTED_KEYS = os.path.join(os.path.dirname(HERE), "megatests", "harvest", "listed_keys.py")
REPORT = "alpha/results-dev/pipeline_info/execution_report_2026-07-01.html"
TRACE = "alpha/results-dev/pipeline_info/execution_trace_2026-07-01.txt"
FAILED = b"<html>Workflow execution completed unsuccessfully!</html>"
PASSED = b"<html>Workflow execution completed successfully!!!</html>"


def etag(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()  # noqa: S324 - an ETag, not a secret


def cache(tmp_path, rows):
    """A cache as the fetcher leaves it: rows of (kind, key, bytes, columns after the range)."""
    raw = tmp_path / "raw"
    raw.mkdir()
    lines = []
    for number, (kind, key, data, extra) in enumerate(rows):
        (raw / f"f{number}").write_bytes(data)
        lines.append("\t".join([kind, key, f"f{number}", "ok", "200", str(len(data)), "1", str(len(data)), "", *extra]))
    (raw / "index.tsv").write_text("\n".join(lines) + "\n")
    return str(raw)


def listed_keys(tmp_path, listing, raw, *arguments):
    database = str(tmp_path / "meta.duckdb")
    connection = duckdb.connect(database)
    connection.execute("create or replace table inv (key varchar, size bigint, etag varchar)")
    connection.executemany("insert into inv values (?, ?, ?)", listing)
    connection.close()
    out = str(tmp_path / "listed-keys.txt")
    result = subprocess.run([sys.executable, LISTED_KEYS, database, out, raw, *arguments], capture_output=True, text=True)
    return result, out


def read(monkeypatch, out, raw):
    monkeypatch.setenv("SHOWCASE_LISTED_KEYS", out)
    return {key: data for _, key, data in raw_files.iter_raw(raw, {"execution_report", "execution_trace"})}


def test_a_report_replaced_at_the_same_size_is_not_read_from_the_cache(tmp_path, monkeypatch):
    """The cache holds a failed run's report; the listing names a passed run's of the same length."""
    assert len(FAILED) == len(PASSED)
    raw = cache(tmp_path, [("execution_report", REPORT, FAILED, [etag(FAILED)]), ("execution_trace", TRACE, b"trace", [etag(b"trace")])])
    result, out = listed_keys(tmp_path, [(REPORT, len(PASSED), etag(PASSED)), (TRACE, 5, etag(b"trace"))], raw)
    assert result.returncode != 0 and REPORT in result.stderr, "the step stops: a parser would have read the old report"
    assert read(monkeypatch, out, raw) == {TRACE: b"trace"}, "and no reader is given the old bytes"


def test_a_fresh_copy_is_read(tmp_path, monkeypatch):
    raw = cache(tmp_path, [("execution_report", REPORT, FAILED, [etag(FAILED)]), ("execution_report", REPORT, PASSED, [etag(PASSED)])])
    os.replace(os.path.join(raw, "f1"), os.path.join(raw, "f0"))  # the fetcher stores a key and range in one place
    index = os.path.join(raw, "index.tsv")
    with open(index) as handle:
        text = handle.read().replace("\tf1\t", "\tf0\t")
    with open(index, "w") as handle:
        handle.write(text)
    result, out = listed_keys(tmp_path, [(REPORT, len(PASSED), etag(PASSED))], raw)
    assert result.returncode == 0, result.stderr
    assert read(monkeypatch, out, raw) == {REPORT: PASSED}, "once, though the index has two rows for it"


def test_a_row_without_an_etag_is_trusted_unless_the_diff_says_the_key_changed(tmp_path, monkeypatch):
    raw = cache(tmp_path, [("execution_report", REPORT, FAILED, [])])  # as an earlier fetcher wrote it
    listing = [(REPORT, len(PASSED), etag(PASSED))]
    result, out = listed_keys(tmp_path, listing, raw)
    assert result.returncode == 0 and read(monkeypatch, out, raw) == {REPORT: FAILED}, "nothing says it changed"
    changed = tmp_path / "changed.txt"
    changed.write_text(REPORT + "\n")
    result, out = listed_keys(tmp_path, listing, raw, "--changed", str(changed))
    assert result.returncode != 0 and "1 cached object" in result.stderr
    assert read(monkeypatch, out, raw) == {}


def test_an_object_of_another_size_is_not_read(tmp_path, monkeypatch):
    raw = cache(tmp_path, [("execution_report", REPORT, FAILED, [etag(FAILED)])])
    result, out = listed_keys(tmp_path, [(REPORT, len(FAILED) + 1, "x")], raw)
    assert result.returncode != 0 and read(monkeypatch, out, raw) == {}
