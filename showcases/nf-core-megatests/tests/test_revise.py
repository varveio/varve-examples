"""Each revision rule, on a made-up record that holds one case of every defect."""
import copy
import json
import os

import revise
HERE = os.path.dirname(os.path.abspath(__file__))
ITEMS = os.path.join(HERE, "fixtures", "items.json")


def load():
    with open(ITEMS) as handle:
        return json.load(handle)


def revised():
    items = load()
    counts = revise.revise(items)
    return {item["path"]: item for item in items}, counts


def test_counts_and_idempotence():
    items = load()
    counts = revise.revise(items)
    assert counts == {"american-spelling": 0, "outcome-is-latest-run": 1, "parent-describes-own-run": 1, "failure-not-inherited": 1, "retired-key": 1, "platform-address": 1,
                      "source-named": 0, "reviewed-wording": 0, "typo": 1, "latest-recorded-run": 2, "empty-folder": 1, "lead": 7, "link-target-present": 0,
                      "local-times": 3, "failed-in": 1, "describes-the-place": 3, "task-describes": 1, "no-sizes": 4, "named-after-dev": 0,
                      "work-dir-note": 0, "run-facts-are-attributes": 4, "failure-as-observed": 1, "later-runs-in-variants": 1}
    again = copy.deepcopy(items)
    assert sum(revise.revise(again).values()) == 0
    assert again == items


def test_facts_of_a_run_are_attributes_never_tags():
    paths, _ = revised()
    for path in paths.values():
        assert not {"nextflow.run-outcome", "nextflow.failure", "nextflow.version", "params.genome"} & path["tags"].keys(), path["path"]
    failed = paths["alpha/results-dev/"]["attributes"]
    assert (failed["nextflow.failure"], failed["nextflow.failure-basis"]) == ("timeout", "message-pattern")
    assert failed["error.reason"] == "Job attempt duration exceeded timeout", "what was observed, in the report's own words"
    assert failed["nextflow.variants-with-later-runs"] == 1
    assert "nextflow.failure" not in paths["alpha/results-dev/aligner_star/"]["attributes"], "a run that did not fail has no failure class"
    assert paths["work/alpha/work-dev/08/c36d4815bb7b1059223696bb832148/"]["attributes"]["nextflow.run-status"] == "succeeded"


def test_a_failure_class_is_a_reading_with_its_basis():
    read = revise.observed_failure
    assert read("tool-error", 1, "Essential container in task exited", False) == (
        "container-exit", "message-pattern", "container exited with code 1: Essential container in task exited")
    assert read("canceled", 143, "", False) == ("terminated", "exit-code", "exit code 143 (terminated)")
    assert read("canceled", 143, "Job attempt duration exceeded timeout", False) == ("timeout", "message-pattern", "Job attempt duration exceeded timeout")
    assert read("out-of-memory", 137, "", False) == ("out-of-memory", "exit-code", "exit code 137 (killed, often out of memory)")
    assert read("other", None, "Something new", False) == ("other", "report-status", "Something new")
    assert read("interrupted", None, "", True) == ("interrupted", "no-exit-code", None)
    assert read("canceled", 143, "", True) == ("terminated", "exit-code", None)


def test_wording_of_names_and_missing_work_directories():
    items = [
        {"path": "x/results-dev-fix/", "description": "Results of nf-core/x's dev branch, from full-size test runs; every dev-branch test run writes here. Nextflow "
                "26.04.0, Fusion.",
         "tags": {"folder.kind": "results-folder", "nf-core.ref": "dev"},
         "attributes": {"description.source": "facts", "nextflow.work-dir-removed": "work/x/work-dev-fix/ (no longer in the bucket)"}},
        {"path": "y/results-1/", "description": "Results of y/, small test (profile test). Its work directory is no longer in the bucket (work directories are removed "
                "after about 30 days).",
         "tags": {"folder.kind": "results-folder"}, "attributes": {"description.source": "facts", "nextflow.work-dir-removed": "scratch/abc/ (no longer in the bucket)"}},
        {"path": "work/x/work-1/aa/bbbb/", "description": "star align on S1 of nf-core/x 1.0 (Nextflow task). Aligns.", "tags": {"folder.kind": "task"},
         "attributes": {"description.source": "facts", "nextflow.process": "X:STAR_ALIGN"}},
    ]
    revise.revise(items)
    assert items[0]["description"] == ("Results of nf-core/x in the folder results-dev-fix, from full-size test runs. "
                                       "Its work directory is not in the listing; work directories here appear to be removed after about 30 days.")
    assert items[0]["tags"]["nf-core.ref"] == "other" and items[0]["attributes"]["nextflow.work-dir-removed"] == "work/x/work-dev-fix/ (not in the listing)"
    assert items[1]["description"] == "Results of y, small test (profile test). Its work directory is not in the listing."
    assert items[2]["description"] == "STAR_ALIGN on S1 of nf-core/x 1.0 (Nextflow task). Aligns."
    again = [dict(item) for item in items]
    assert sum(revise.revise(again).values()) == 0


def test_a_results_folder_is_described_as_a_place_and_its_run_is_in_attributes():
    paths, _ = revised()
    parent = paths["alpha/results-dev/"]
    assert parent["description"] == "Results of nf-core/alpha's dev branch, from full-size test runs; every dev-branch test run writes here."
    facts = parent["attributes"]
    assert facts["nextflow.latest-status"] == "failed" and facts["nextflow.started"] == "2025-10-11T10:50:07", "a local time, no zone"
    assert facts["nextflow.failed-in"] == "INDEX (genome.fa)" and facts["error.process"] == "ALPHA:INDEX (genome.fa)"
    assert facts["error.reason"] == "Job attempt duration exceeded timeout"
    assert (facts["nextflow.runs"], facts["nextflow.runs-succeeded"]) == (3, 1)
    variant = paths["alpha/results-dev/aligner_star/"]
    assert variant["description"] == "Results of nf-core/alpha dev branch, variant aligner_star, full-size test (profile test_full)."
    assert (variant["attributes"]["nextflow.runs"], variant["attributes"]["nextflow.runs-succeeded"]) == (2, 1)
    assert paths["beta/results-1111111111111111111111111111111111111111/"]["description"] == (
        "Results of nf-core/beta 2.2.1 (released 2022-08-25), from full-size test runs.")


def test_place_text_reads_every_form_the_build_and_earlier_revisions_wrote():
    tail = "Results of nf-core/x 1.0, from full-size test runs."
    led = "Latest recorded run failed in ALIGN (S1) on 2026-12-09 after 1h 48m (119.9 CPU hours): a tool exited with an error (boom). 5 runs are recorded here; 2 succeeded. "
    assert revise.place_text(led + tail + " Nextflow 26.04.0, Fusion.") == (tail, {"runs": 5, "succeeded": 2, "reason": "a tool exited with an error (boom)"})
    old = ("One recorded run, which failed on 2026-10-10. It took 27s. It failed: the pipeline code failed (Script compilation error). "
           "It holds only run records (pipeline_info); no outputs were published. ")
    text, facts = revise.place_text(old + tail)
    assert text == "Results of nf-core/x 1.0, from full-size test runs. It holds only run records (pipeline_info); no outputs were published."
    assert facts == {"runs": 1, "reason": "the pipeline code failed (Script compilation error)"}
    assert revise.place_text(tail) == (tail, {}), "nothing to remove the second time"
    assert revise.place_text("A description in no known form.") == (None, {})


def test_a_task_is_described_by_what_it_is():
    paths, _ = revised()
    assert paths["work/alpha/work-dev/08/c36d4815bb7b1059223696bb832148/"]["description"] == (
        "fastp on S1 (Nextflow task). Perform adapter/quality trimming on sequencing reads.")
    failed = ("align on S1 of nf-core/x dev branch: failed with exit code 1 after 23m 28s, container peak memory 9.5 GiB. Last error line: TypeError: bad. "
              "Its failure stopped the run whose outputs are in x/results-dev/. Aligns reads.")
    assert revise.task_text(failed, "TypeError: bad") == "align on S1 of nf-core/x dev branch (Nextflow task). Aligns reads."
    assert revise.task_text("Nextflow task. Has no Nextflow command files.", None) is None


def test_platform_address_and_retired_key_are_dropped():
    paths, _ = revised()
    assert "edam.format" not in paths["alpha/results-dev/aligner_star/fastqc/"]["tags"]
    assert "params.input" not in paths["alpha/results-dev/aligner_star/"]["attributes"]


def test_no_description_states_a_size_or_a_count():
    paths, _ = revised()
    assert paths["alpha/results-dev/aligner_star/fastqc/"]["description"] == "FastQC gives general quality metrics about your sequenced reads. (from the 1.0.0 output docs)"
    assert paths["alpha/results-dev/aligner_star/pipeline_info/"]["description"] == (
        "Launch records of nf-core/alpha dev branch: Nextflow's execution reports, traces and params files.")
    assert paths[".cache/0a1b2c3d-0000-4000-8000-000000000001/"]["description"] == "Run new_poincare of nf-core/alpha dev branch on 2026-07-03: Nextflow's resume cache."
    empty = paths["alpha/results-dev/aligner_star/trimgalore/"]
    assert empty["description"] == "No files are left here, only empty folder markers. The 1.0.0 output docs describe this folder under “TrimGalore”."
    assert empty["attributes"]["description.source"] == "facts"


def test_other_peoples_words_are_left_alone():
    paths, _ = revised()
    assert "peform" in paths["notes/"]["description"]
    assert paths["alpha/"]["description"] == "nf-core/alpha: A made-up pipeline."


def test_a_link_to_a_folder_the_listing_no_longer_holds(tmp_path):
    duckdb = __import__("pytest").importorskip("duckdb")
    listing = str(tmp_path / "part-0.parquet")
    rows = "('work/alpha/work-dev/08/c36d/.command.run', 10), ('alpha/results-dev/x.txt', 5)"
    duckdb.connect().execute(f"copy (select * from (values {rows}) t(key, size)) to '{listing}' (format parquet)")
    items = [
        {"path": "alpha/results-dev/", "description": "Latest recorded run a failed on 2026-01-01.", "tags": {"folder.kind": "results-folder"},
         "attributes": {"description.source": "facts", "nextflow.work-dir": "/fusion/s3/nf-core-awsmegatests/work/alpha/work-dev",
                        "error.task-dir": "work/alpha/work-dev/08/c36d/"}},
        {"path": "beta/results-1/", "description": "Latest recorded run b failed on 2026-01-01.", "tags": {"folder.kind": "results-folder"},
         "attributes": {"description.source": "facts", "nextflow.work-dir": "s3://nf-core-awsmegatests/work/beta/work-1",
                        "error.task-dir": "work/beta/work-1/aa/bbbb/"}},
    ]
    counts = revise.revise(items, str(tmp_path / "*.parquet"))
    kept, gone = items[0]["attributes"], items[1]["attributes"]
    assert kept["nextflow.work-dir"] == "work/alpha/work-dev/" and kept["error.task-dir"] == "work/alpha/work-dev/08/c36d/"
    assert "nextflow.work-dir" not in gone and "error.task-dir" not in gone
    assert gone["nextflow.work-dir-removed"] == "work/beta/work-1/ (not in the listing)"
    assert gone["error.task-dir-removed"] == "work/beta/work-1/aa/bbbb/ (not in the listing)"
    assert items[1]["description"].endswith("Its work directory is not in the listing; work directories here appear to be removed after about 30 days.")
    assert "work directory" not in items[0]["description"]
    assert counts["link-target-present"] == 2
    assert revise.revise(items, str(tmp_path / "*.parquet"))["link-target-present"] == 0


def test_british_spellings_of_an_earlier_build_are_renamed():
    old = [{"path": "a/", "description": "x", "tags": {"folder.kind": "task", "nextflow.failure": "cancel" + "led"},
            "attributes": {"tool.licen" + "ce": "MIT", "description.source": "nf-core-catalog" + "ue", "folder.note": "publication-arte" + "fact"}}]
    assert revise.revise(old)["american-spelling"] == 1
    assert old[0]["attributes"].pop("nextflow.failure") == "terminated" and old[0]["attributes"].pop("nextflow.failure-basis") == "exit-code"
    assert old[0]["attributes"] == {"tool.license": "MIT", "description.source": "nf-core-catalog", "folder.note": "publication-artifact"}
    assert revise.revise(old)["american-spelling"] == 0
