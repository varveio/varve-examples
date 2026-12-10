"""The update: two made-up listings, a made-up record; a run is added, a run changes, a work folder is deleted."""
import json
import os
import subprocess
import sys

import listing_diff
import pytest
import record as rec
import update

duckdb = pytest.importorskip("duckdb")

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(os.path.dirname(HERE), "megatests")
SETTINGS = os.path.join(HERE, "fixtures", "record-settings.json")
TASK = "work/alpha/work-dev/08/c36d4815bb7b1059223696bb832148/"

OLD = [
    ("alpha/results-dev/pipeline_info/execution_report_2026-07-01.html", 100, "a"),
    ("alpha/results-dev/aligner_star/pipeline_info/execution_report_2026-07-03.html", 100, "b"),
    ("alpha/results-dev/aligner_star/fastqc/s1.html", 10, "c"),
    ("alpha/results-dev/aligner_star/trimgalore/", 0, "m"),
    ("beta/results-1111111111111111111111111111111111111111/pipeline_info/trace.txt", 50, "d"),
    (TASK + ".command.run", 5, "e"),
    ("notes/readme.txt", 1, "f"),
]
NEW = [
    OLD[0],
    ("alpha/results-dev/aligner_star/pipeline_info/execution_report_2026-07-03.html", 120, "b2"),  # a run changed
    ("alpha/results-dev/aligner_star/pipeline_info/execution_report_2026-08-01.html", 90, "g"),  # a run was added
    OLD[2],
    OLD[3],
    OLD[4],
    ("alpha/results-2222222/pipeline_info/execution_report_2026-08-02.html", 80, "h"),  # a new results folder
    OLD[6],
]  # and the task's work folder is gone


def listing(tmp_path, name, rows):
    folder = tmp_path / name
    folder.mkdir()
    values = ", ".join(f"('{key}', {size}, '{etag}')" for key, size, etag in rows)
    duckdb.connect().execute(f"copy (select * from (values {values}) t(key, size, etag)) to '{folder / 'part-0.parquet'}' (format parquet)")
    return str(folder / "*.parquet")


def tool(name, *arguments, expect=0):
    result = subprocess.run([sys.executable, os.path.join(TOOLS, name), *arguments], capture_output=True, text=True)
    assert result.returncode == expect, f"{name} exited {result.returncode}\n{result.stdout}\n{result.stderr}"
    return result.stdout + result.stderr


def test_the_diff_counts_objects_and_folders(tmp_path):
    connection = listing_diff.connect(listing(tmp_path, "old", OLD), listing(tmp_path, "new", NEW))
    result = listing_diff.summary(connection)
    assert {state: entry["count"] for state, entry in result["objects"].items()} == {"new": 2, "changed": 1, "gone": 1, "same": 5}
    assert result["folders"]["results folders"] == {"appeared": 1, "gone": 0, "in both": 2}
    assert result["folders"]["task folders"] == {"appeared": 0, "gone": 1, "in both": 0}
    assert result["folders"]["folders with new or changed run files"] == {"count": 2}
    touched = listing_diff.touched_folders(connection)
    assert "alpha/results-dev/aligner_star/" in touched and "alpha/" in touched and "alpha/results-2222222/" in touched
    assert "beta/" not in touched and "notes/" not in touched and "work/" not in touched
    assert "objects:" in listing_diff.report(result)


def loaded_items():
    with open(os.path.join(HERE, "fixtures", "items.json")) as handle:
        return json.load(handle)


def built_items():
    """What a build on the new listing would make: new facts everywhere, a new folder, and no task."""
    items = [dict(item, description=(item.get("description") or "") + " (rebuilt)") for item in loaded_items() if item["path"] != TASK]
    items.append({"path": "alpha/results-2222222/", "description": "A new results folder.", "tags": {"folder.kind": "results-folder"},
                  "attributes": {"description.source": "facts"}})
    return items


def merged(tmp_path):
    connection = listing_diff.connect(listing(tmp_path, "old", OLD), listing(tmp_path, "new", NEW))
    touched = listing_diff.touched_folders(connection)
    loaded = loaded_items()
    present = {item["path"]: sum(1 for key, _, _ in NEW if key.startswith(item["path"])) for item in loaded if item["path"]}
    present[".cache/0a1b2c3d-0000-4000-8000-000000000001/"] = 1  # not in these listings; keep it out of the story
    return update.merge(loaded, built_items(), touched, present, "2026-08-02")


def test_a_report_replaced_at_the_same_size_is_a_changed_key(tmp_path):
    report = "alpha/results-dev/pipeline_info/execution_report_2026-07-01.html"
    old = listing(tmp_path, "old", [(report, 100, "failed-run"), ("notes/readme.txt", 1, "f")])
    new = listing(tmp_path, "new", [(report, 100, "passed-run"), ("notes/readme.txt", 1, "f")])
    out = tmp_path / "changed.txt"
    tool("listing_diff.py", old, new, "--changed-keys", str(out))
    assert out.read_text() == report + "\n", "the fetcher and the cache's readers are told of it"


def test_merge_touches_only_what_the_bucket_changed(tmp_path):
    items, counts = merged(tmp_path)
    paths = {item["path"]: item for item in items}
    assert counts == {"new": 1, "rederived": 4, "returned": 0, "kept": 5, "removed": 1}
    assert paths["alpha/results-dev/aligner_star/"]["description"].endswith("(rebuilt)"), "a folder with a changed and an added run is derived again"
    assert paths["alpha/results-dev/"]["description"].endswith("(rebuilt)"), "and so is its parent, which holds those objects too"
    assert not paths["beta/results-1111111111111111111111111111111111111111/"]["description"].endswith("(rebuilt)"), "an unchanged folder is left alone"
    assert not paths["notes/"]["description"].endswith("(rebuilt)")
    assert paths["alpha/results-2222222/"]["description"] == "A new results folder."
    gone = paths[TASK]
    assert gone["tags"]["folder.state"] == "removed" and gone["attributes"]["removed.as-of"] == "2026-08-02"
    assert gone["attributes"]["task.peak-rss-bytes"] == 1395864371, "a folder that is gone keeps its facts"
    assert not paths[""].get("description", "").endswith("(rebuilt)"), "the root is never taken from a build"

    again, counts = update.merge(items, built_items(), set(), {path: (0 if path == TASK else 1) for path in paths}, "2026-09-01")
    assert counts == {"new": 0, "rederived": 0, "returned": 0, "kept": 11, "removed": 0}
    assert again == items, "a second update with no change in the bucket changes nothing"


def test_a_removed_folder_that_returns_is_derived_again(tmp_path):
    items, _ = merged(tmp_path)
    built = built_items() + [{"path": TASK, "description": "back", "tags": {"folder.kind": "task"}, "attributes": {"description.source": "facts"}}]
    again, counts = update.merge(items, built, set(), {item["path"]: 1 for item in items if item["path"]}, "2026-09-01")
    assert counts["returned"] == 1
    assert "folder.state" not in {item["path"]: item for item in again}[TASK]["tags"]


def test_an_update_writes_only_changed_paths_and_keeps_a_persons_edit(tmp_path, varve_bin):
    home, state, first, second = str(tmp_path / "home"), str(tmp_path / "loaded.json"), str(tmp_path / "first.json"), str(tmp_path / "second.json")
    tool("revise.py", os.path.join(HERE, "fixtures", "items.json"), first)
    tool("load.py", home, first, "--settings", SETTINGS, "--state", state)
    record = rec.Record(home)
    record.run("edit", "megatests:alpha/results-dev/aligner_star/", "--no-refresh", "-d", "Checked by hand on 3 August.")

    items, _ = merged(tmp_path)
    rec.write_json(str(tmp_path / "merged.json"), items)
    tool("revise.py", str(tmp_path / "merged.json"), second)
    output = tool("load.py", home, second, "--settings", SETTINGS, "--previous", state, "--only-changed", "--state", state)
    assert "kept 1 descriptions" in output and "are as the last load left them and are not sent" in output
    paths = {path["path"]: path for path in record.paths("megatests")}
    assert paths["alpha/results-dev/aligner_star/"]["description"] == "Checked by hand on 3 August."
    assert paths[TASK]["tags"]["folder.state"] == "removed", "the folder that is gone stays registered, marked"
    assert "alpha/results-2222222/" in paths
    assert len(paths) == 12

    again = tool("load.py", home, second, "--settings", SETTINGS, "--previous", state, "--only-changed", "--state", state)
    assert "11 items are as the last load left them" in again and "created" not in again


def test_a_registered_object_is_present_when_its_key_is(tmp_path):
    import listing_folders
    glob = listing(tmp_path, "one", [("mag/db.tar.gz", 10, "a"), ("mag/results/x", 1, "b")])
    assert listing_folders.objects_under(glob, {"mag/db.tar.gz", "mag/", "mag/gone.tar.gz", "other/"}) == {"mag/db.tar.gz": 1, "mag/": 2, "mag/gone.tar.gz": 0, "other/": 0}
