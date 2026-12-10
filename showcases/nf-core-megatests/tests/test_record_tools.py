"""End to end on a made-up record: revise, load, check, pack, export and compare, with no network."""
import json
import os
import subprocess
import sys

import pytest
import record as rec
import scan
HERE = os.path.dirname(os.path.abspath(__file__))
ITEMS = os.path.join(HERE, "fixtures", "items.json")
SETTINGS = os.path.join(HERE, "fixtures", "record-settings.json")

TOOLS = os.path.join(os.path.dirname(HERE), "megatests")


def tool(name, *arguments, expect=0):
    result = subprocess.run([sys.executable, os.path.join(TOOLS, name), *arguments], capture_output=True, text=True)
    assert result.returncode == expect, f"{name} exited {result.returncode}\n{result.stdout}\n{result.stderr}"
    return result.stdout + result.stderr


@pytest.fixture
def built(varve_bin, tmp_path):
    """A fresh home loaded with the revised fixture items."""
    home, items, state = str(tmp_path / "home"), str(tmp_path / "items.json"), str(tmp_path / "loaded.json")
    tool("revise.py", ITEMS, items, "--report", str(tmp_path / "revise.json"))
    tool("load.py", home, items, "--settings", SETTINGS, "--state", state)
    return {"home": home, "items": items, "state": state, "tmp": tmp_path, "record": rec.Record(home)}


def test_load_writes_the_record_and_its_settings(built):
    record = built["record"]
    storage = record.storage("megatests")
    assert storage["live_listing"] is False and storage["anonymous"] is True
    paths = {path["path"]: path for path in record.paths("megatests")}
    assert len(paths) == 11
    root = paths[""]["attributes"]
    view = json.loads(root["ui.view.failed-runs"])
    answer = view.pop("answer", None)
    assert view == {"title": "Failed runs, largest first", "question": "Which runs failed and still hold the most data?",
                    "note": "Folders whose latest recorded run failed.", "order": 1,
                    "query": "view=paths&q=%40nextflow.latest-status%3Afailed&sort=-size&cols=t%3Anf-core.pipeline%2Ca%3Aerror.process"}
    if record.has_query():  # answers are computed with the query language, which came after v0.1.0
        assert answer == "1 folders"
        assert json.loads(root["ui.view.runs-by-cpu-hours"])["answer"] == "2 runs · most: alpha old_joliot 195.7 CPU hours"
        assert json.loads(root["ui.view.by-pipeline"])["answer"] == "alpha 6"
    else:
        assert answer is None
    assert json.loads(root["ui.featured-tags"]) == ["nf-core.pipeline"]
    assert "nextflow.failure" not in paths["alpha/results-dev/aligner_star/"]["effective_tags"], "nothing about a run flows down as a tag"
    if record.has_query():  # the query language came after v0.1.0
        failed = record.json("find", "megatests:", "-q", "@nextflow.latest-status:failed")
        assert [item["path"] for item in failed["items"]] == ["alpha/results-dev/"]


def test_check_passes_then_catches_each_defect(built, tmp_path):
    assert "check: passed" in tool("check.py", built["home"], "--settings", SETTINGS)

    # The unrevised items carry every defect the checks are for.
    raw_home = str(tmp_path / "raw-home")
    tool("load.py", raw_home, ITEMS, "--settings", SETTINGS)
    output = tool("check.py", raw_home, "--settings", SETTINGS, expect=1)
    for name in ("outcome", "run-facts", "wording", "secrets"):
        assert f"check: {name:<12} FAILED" in output, output
    assert "nextflow.failure is a tag; a fact of a run is an attribute" in output
    assert "the description says succeeded, latest status failed" in output

    if built["record"].has_query():
        # An answer written by an earlier load goes stale when the record changes; the check sees it.
        built["record"].run("edit", "megatests:alpha/results-dev/", "--no-refresh", "--attr-json", "nextflow.cpu-hours=500")
        assert "ui.view.runs-by-cpu-hours: its answer is not what the record says now" in tool("check.py", built["home"], "--settings", SETTINGS, expect=1)

    built["record"].run("storage", "edit", "megatests", "--live-listing")
    assert "live listing is on" in tool("check.py", built["home"], "--settings", SETTINGS, expect=1)


def test_dry_run_writes_nothing(varve_bin, tmp_path):
    home = str(tmp_path / "home")
    output = tool("load.py", home, ITEMS, "--settings", SETTINGS, "--dry-run")
    assert "dry run, nothing written" in output
    assert rec.Record(home).storage("megatests") is None


def test_reload_keeps_a_persons_edit_and_removes_what_is_gone(built, tmp_path):
    record = built["record"]
    record.run("edit", "megatests:alpha/", "--no-refresh", "-d", "Corrected by a person.")
    items = json.load(open(built["items"]))
    items = [item for item in items if item["path"] != "notes/"]
    del next(item for item in items if item["path"] == "alpha/results-dev/")["attributes"]["nextflow.runs"]
    newer = str(tmp_path / "newer.json")
    json.dump(items, open(newer, "w"))

    output = tool("load.py", built["home"], newer, "--settings", SETTINGS, "--previous", built["state"])
    assert "kept 1 descriptions" in output and "removing 1 keys and 1 paths" in output
    paths = {path["path"]: path for path in record.paths("megatests")}
    assert paths["alpha/"]["description"] == "Corrected by a person."
    assert "notes/" not in paths
    assert "nextflow.runs" not in paths["alpha/results-dev/"]["attributes"]

    again = tool("load.py", built["home"], newer, "--settings", SETTINGS, "--previous", built["state"], "--dry-run")
    assert "unchanged" in again and "updated" not in again and "created" not in again


def test_export_and_compare(built, tmp_path):
    reference_home = str(tmp_path / "reference-home")
    tool("load.py", reference_home, ITEMS, "--settings", SETTINGS)
    reference, rebuilt = str(tmp_path / "reference.json"), str(tmp_path / "rebuilt.json")
    tool("record.py", reference_home, reference)
    tool("record.py", built["home"], rebuilt)

    output = tool("compare.py", reference, rebuilt, "--revised", "--settings", SETTINGS)
    assert "0 only in the reference, 0 only in the rebuild" in output
    assert "compare: 0 unexplained differences" in output
    plain = tool("compare.py", reference, rebuilt, "--settings", SETTINGS, expect=1)
    assert "unexplained" in plain
    # A rebuild that skipped the revisions is not "identical": every unrevised path is unexplained.
    skipped = tool("compare.py", reference, reference, "--revised", "--settings", SETTINGS, expect=1)
    assert "compare: 0 unexplained" not in skipped


def test_pack_is_reproducible_and_holds_only_the_record(built, tmp_path):
    out = str(tmp_path / "pack")
    tool("pack.py", built["home"], out, "--name", "fixture", "--date", "2026-01-01", "--settings", SETTINGS)
    manifest = json.load(open(os.path.join(out, "fixture.manifest.json")))
    first = manifest["sha256"]
    tool("pack.py", built["home"], out, "--name", "fixture", "--date", "2026-01-01", "--settings", SETTINGS)
    assert json.load(open(os.path.join(out, "fixture.manifest.json")))["sha256"] == first
    assert manifest["counts"]["registered_paths"] == 10 and manifest["storage"]["live_listing"] is False
    names = subprocess.run(["tar", "-tzf", os.path.join(out, "fixture.tar.gz")], capture_output=True, text=True).stdout.split()
    assert names == ["db/", "db/varve.db"]

    assert "--name is a file name" in tool("pack.py", built["home"], out, "--name", "../escape", "--settings", SETTINGS, expect=2)
    assert not os.path.exists(str(tmp_path / "escape.tar.gz"))

    built["record"].run("storage", "edit", "megatests", "--live-listing")
    assert "live listing on for ['megatests']" in tool("pack.py", built["home"], out, "--name", "refused", "--settings", SETTINGS, expect=2)


def test_scan_finds_what_it_should_and_never_prints_it(tmp_path):
    secret = "https://hooks.slack.com/services/" + "T000/B000/" + "x" * 24
    (tmp_path / "leak.json").write_text(json.dumps({"HOOK_URL": secret.upper(), "key": "AKIA" + "A" * 16}))
    (tmp_path / "clean.json").write_text(json.dumps({"input": "https://example.org/workspaces/sheet.csv", "note": "tokens are counted, not kept"}))
    hits = {(os.path.basename(path), name) for path, name, _ in scan.scan([str(tmp_path)])}
    assert hits == {("leak.json", "slack-webhook"), ("leak.json", "webhook-field"), ("leak.json", "aws-access-key")}, "patterns match whatever the case"
    output = tool("scan.py", str(tmp_path), expect=1)
    assert secret not in output and secret.upper() not in output and "AKIA" not in output
    assert tool("scan.py", str(tmp_path / "no-such-folder"), expect=2), "a path that does not exist is an error, not a clean scan"
    assert scan.is_credential("see https://discord.com/api/webhooks/1/abc") and not scan.is_credential("GRCh38")


def test_scan_finds_a_match_across_a_chunk_seam(tmp_path, monkeypatch):
    monkeypatch.setattr(scan, "CHUNK", 4096)
    monkeypatch.setattr(scan, "OVERLAP", 256)
    token = b"xoxb-" + b"1" * 40
    for offset in (4096 - 3, 4096 - 30, 4096, 8192 - 5):
        (tmp_path / "blob.bin").write_bytes(b"\0" * offset + token + b"\0" * 5000)
        assert scan.scan_file(str(tmp_path / "blob.bin")) == {"slack-token": 1}, offset


def test_scan_allow_list_accepts_only_the_listed_count(tmp_path):
    leak = tmp_path / "fixture.json"
    leak.write_text('{"hook_url": "x"}')
    allow = tmp_path / "allow.tsv"
    allow.write_text(f"{leak}\twebhook-field\t1\n")
    assert "0 hits" in tool("scan.py", "--allow", str(allow), str(leak))
    leak.write_text('{"hook_url": "x", "other": "hook_url"}')
    tool("scan.py", "--allow", str(allow), str(leak), expect=1)
