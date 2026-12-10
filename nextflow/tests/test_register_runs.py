"""End to end: the fixture bucket registered into a fresh Varve record, with no network."""
import json
import subprocess

import register_runs


def run(varve, *arguments):
    result = subprocess.run([varve, *arguments], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return result.stdout


def record(varve, target="lab:"):
    """The registered paths under target, without the storage root that adding a bucket registers."""
    items = json.loads(run(varve, "find", target, "--all", "-o", "json"))["items"]
    return {item["path"]: item for item in items if item["path"]}


def add_bucket(varve):
    # Adding a bucket lists nothing; the dead proxy in the test environment would stop it anyway.
    run(varve, "storage", "add", "s3://example-lab", "--s3-region", "eu-west-1", "--slug", "lab")


def test_register_a_bucket_prefix(varve, fixture_bucket, capsys):
    add_bucket(varve)

    assert register_runs.main([fixture_bucket, "lab:", "--dry-run"]) == 0
    assert record(varve) == {}, "a dry run writes nothing"
    assert capsys.readouterr().out.splitlines() == [
        "created    lab:demux/2026/run7/", "created    lab:demux/2026/run8/",
        "created    lab:rnaseq/results-1111111/", "created    lab:rnaseq/results-2222222/"]

    assert register_runs.main([fixture_bucket, "lab:"]) == 0
    paths = record(varve)
    assert sorted(paths) == ["demux/2026/run7/", "demux/2026/run8/", "rnaseq/results-1111111/", "rnaseq/results-2222222/"]
    failed = paths["rnaseq/results-1111111/"]
    assert failed["tags"] == {} and failed["attributes"]["nextflow.failure"] == "timeout"
    assert "nextflow.failure" not in paths["rnaseq/results-2222222/"]["attributes"]
    assert failed["attributes"]["nextflow.started"] == "2026-01-10T08:00:12", "local time, no zone asserted"
    assert failed["attributes"]["nextflow.run-name"] == "sleepy_curie"
    assert failed["attributes"]["nextflow.cpu-hours"] == 212.4
    assert failed["attributes"]["nextflow.duration-s"] == 16230
    assert failed["attributes"]["error.process"].endswith("RSEM_CALCULATEEXPRESSION (SAMPLE_B)")
    assert failed["description"].startswith("Latest recorded run sleepy_curie failed on 2026-01-10 after 4h 30m")
    assert "hook" not in json.dumps(paths), "no credential-shaped parameter reaches the record"

    if "--query" in run(varve, "find", "--help"):  # the query language, which filters by attribute, came after v0.1.0
        by_outcome = json.loads(run(varve, "find", "lab:", "-q", "@nextflow.latest-status:failed", "-o", "json"))
        assert [item["path"] for item in by_outcome["items"]] == ["rnaseq/results-1111111/"]


def test_a_second_run_changes_nothing_and_keeps_a_persons_description(varve, fixture_bucket, capsys):
    add_bucket(varve)
    assert register_runs.main([fixture_bucket, "lab:"]) == 0
    capsys.readouterr()

    assert register_runs.main([fixture_bucket, "lab:"]) == 0
    assert all(line.startswith("unchanged") for line in capsys.readouterr().out.splitlines())

    run(varve, "edit", "lab:demux/2026/run8/", "--no-refresh", "-d", "Lane 1 was re-run by hand; see the lab notebook.")
    assert register_runs.main([fixture_bucket, "lab:"]) == 0
    after = record(varve)["demux/2026/run8/"]
    assert after["description"] == "Lane 1 was re-run by hand; see the lab notebook."
    assert after["attributes"]["nextflow.run-name"] == "clever_lovelace", "the facts are still kept current"


def test_a_prefix_and_a_parameter(varve, fixture_bucket):
    add_bucket(varve)
    assert register_runs.main([fixture_bucket + "/rnaseq", "lab:rnaseq", "--param", "outdir", "--param", "hook_url"]) == 0
    paths = record(varve)
    assert sorted(paths) == ["rnaseq/results-1111111/", "rnaseq/results-2222222/"]
    attributes = paths["rnaseq/results-1111111/"]["attributes"]
    assert attributes["params.outdir"] == "s3://example-lab/rnaseq/results-1111111"
    assert "params.hook_url" not in attributes, "a credential-shaped value is dropped even when its name is asked for"


def test_a_local_folder(varve, fixture_bucket, tmp_path):
    import shutil
    local = tmp_path / "results"
    shutil.copytree(fixture_bucket, local)
    run(varve, "storage", "add", str(local), "--slug", "disk")
    assert register_runs.main([str(local), str(local)]) == 0
    paths = record(varve, str(local))
    assert sum(path.endswith("rnaseq/results-2222222") for path in paths) == 1


def test_exit_statuses(varve, fixture_bucket, tmp_path):
    assert register_runs.main([str(tmp_path / "missing"), "lab:"]) == 2
    assert register_runs.main([fixture_bucket + "/notes", "lab:"]) == 1
    assert register_runs.main([fixture_bucket, "nowhere:"]) == 3


def test_a_folder_that_failed_and_then_succeeded_loses_its_error_facts(varve, fixture_bucket, tmp_path):
    import shutil
    local = tmp_path / "copy"
    shutil.copytree(fixture_bucket, local)
    add_bucket(varve)
    assert register_runs.main([str(local), "lab:"]) == 0
    before = record(varve)["rnaseq/results-1111111/"]
    assert before["attributes"]["nextflow.failure"] == "timeout" and "error.process" in before["attributes"]
    run(varve, "edit", "lab:rnaseq/results-1111111/", "--no-refresh", "--attr", "owner=core-facility")

    good = fixture_bucket + "/rnaseq/results-2222222/pipeline_info/execution_report_2026-02-02_10-30-00.html"
    shutil.copy(good, local / "rnaseq/results-1111111/pipeline_info/execution_report_2026-03-01_09-00-00.html")
    assert register_runs.main([str(local), "lab:"]) == 0
    after = record(varve)["rnaseq/results-1111111/"]
    assert after["attributes"]["nextflow.latest-status"] == "succeeded" and "nextflow.failure" not in after["attributes"]
    assert not [key for key in after["attributes"] if key.startswith("error.")], "the earlier failure's facts are cleared"
    assert after["attributes"]["owner"] == "core-facility", "a key the script does not own is left alone"
    assert after["attributes"]["nextflow.runs-recorded"] == 2


def test_nothing_is_written_when_the_record_cannot_be_read(varve, fixture_bucket, tmp_path, monkeypatch):
    add_bucket(varve)
    assert register_runs.main([fixture_bucket, "lab:"]) == 0
    run(varve, "edit", "lab:demux/2026/run8/", "--no-refresh", "-d", "A person wrote this.")
    broken = tmp_path / "varve-find-fails"
    broken.write_text(f'#!/bin/sh\n[ "$1" = find ] && {{ echo "boom" >&2; exit 1; }}\nexec "{varve}" "$@"\n')
    broken.chmod(0o755)
    monkeypatch.setenv("VARVE_BIN", str(broken))
    assert register_runs.main([fixture_bucket, "lab:", "--varve", str(broken)]) == 3
    assert record(varve)["demux/2026/run8/"]["description"] == "A person wrote this."
