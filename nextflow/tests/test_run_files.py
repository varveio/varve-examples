"""Parsers and item building, on the synthetic fixture bucket."""
import json
import os

import pytest

import run_files as nf

INFO = "rnaseq/results-1111111/pipeline_info/"


def read(fixture_bucket, relative):
    with open(os.path.join(fixture_bucket, relative)) as handle:
        return handle.read()


def test_units():
    assert nf.seconds("19h 13m 49s") == 69229
    assert nf.seconds("80ms") == pytest.approx(0.08)
    assert nf.seconds("1500") == 1.5
    assert nf.seconds("-") is None
    assert nf.nbytes("1.5 GB") == 1610612736
    assert nf.nbytes("512 B") == 512
    assert nf.nbytes("-") is None
    assert nf.percent("93.5%") == 93.5
    assert nf.duration_words(69229) == "19h 13m"
    assert nf.duration_words(245) == "4m 5s"
    assert nf.local_time("05-Dec-2025 18:27:22") == "2025-12-05T18:27:22", "the report states no zone, so none is added"
    assert nf.local_time("yesterday") is None
    assert nf.seconds("1..2h") is None and nf.seconds("2h junk") is None and nf.nbytes("1..5 GB") is None


def test_report_of_a_failed_run(fixture_bucket):
    report = nf.parse_report(read(fixture_bucket, INFO + "execution_report_2026-01-10_08-00-00.html"))
    assert report["run_name"] == "sleepy_curie"
    assert report["status"] == "failed"
    assert (report["tasks_succeeded"], report["tasks_cached"], report["tasks_ignored"], report["tasks_failed"]) == (41, 0, 0, 1)
    assert report["retries"] == 0
    assert report["duration_s"] == 4 * 3600 + 30 * 60 + 30
    assert report["cpu_hours"] == 212.4
    assert report["work_dir"] == "s3://example-lab/work/rnaseq/work-1111111"
    assert report["session"] == "0a1b2c3d-1111-4222-8333-444455556666"
    assert report["revision"] == "1.2.0"
    assert report["commit"] == "a1b2c3d4" * 5
    assert report["profile"] == "test_full"
    assert report["nextflow"] == "25.04.6"
    assert report["command_outdir"] == "s3://example-lab/rnaseq/results-1111111"
    assert report["error_process"] == "EXAMPLE_RNASEQ:RNASEQ:QUANTIFY:RSEM_CALCULATEEXPRESSION (SAMPLE_B)"
    assert report["error_cause"] == "Job attempt duration exceeded timeout"
    assert report["error_task_dir"] == "s3://example-lab/work/rnaseq/work-1111111/39/e227717d851ac8df4dd3f5c2773b6d"
    assert report["error_exit"] == "null"


def test_report_of_a_successful_resumed_run(fixture_bucket):
    report = nf.parse_report(read(fixture_bucket, "rnaseq/results-2222222/pipeline_info/execution_report_2026-02-02_10-30-00.html"))
    assert report["status"] == "succeeded"
    assert report["resumed"] is True
    assert report["tasks_cached"] == 2
    assert report["error_process"] is None


def test_report_cut_short():
    assert nf.parse_report("<html><body>")["status"] == "truncated"


def test_trace(fixture_bucket):
    text = read(fixture_bucket, INFO + "execution_trace_2026-01-10_08-00-00.txt")
    tasks = nf.parse_trace(text)
    assert nf.trace_header(text)[:4] == ["task_id", "hash", "native_id", "name"]
    assert [task["status"] for task in tasks] == ["COMPLETED", "COMPLETED", "FAILED"]
    failed = tasks[2]
    assert failed["hash"] == "39/e22771"
    assert failed["process"] == "EXAMPLE_RNASEQ:RNASEQ:QUANTIFY:RSEM_CALCULATEEXPRESSION"
    assert failed["module"] == "RSEM_CALCULATEEXPRESSION"
    assert failed["tag"] == "SAMPLE_B"
    assert failed["exit"] == "-"
    assert failed["realtime_s"] == 3 * 3600 + 17 * 60
    assert tasks[1]["peak_rss"] == int(36.5 * 2**30)
    assert tasks[1]["cpu_pct"] == 1100.5


def test_trace_that_is_html():
    with pytest.raises(ValueError):
        nf.parse_trace("<html>Access denied</html>")


def test_params_keep_only_the_allow_list(fixture_bucket):
    text = read(fixture_bucket, INFO + "params_2026-01-10_08-00-41.json")
    assert "hook_url" in json.loads(text), "the fixture must hold a field that looks like a credential"
    assert nf.parse_params(text) == {"input": "https://example.org/samplesheets/full.csv", "genome": "GRCh38", "aligner": "star_rsem"}
    assert nf.parse_params(text, ()) == {}
    assert nf.parse_params(text, ("outdir",)) == {"outdir": "s3://example-lab/rnaseq/results-1111111"}


def test_params_drop_a_credential_even_when_allowed():
    text = json.dumps({"input": "https://example.org/x.csv?X-Amz-Signature=abc", "hook_url": "https://example.invalid/hook/NOT-A-REAL-SECRET", "n": 3})
    assert nf.parse_params(text, ("input", "hook_url", "n")) == {"n": "3"}


def test_versions(fixture_bucket):
    rows = nf.parse_versions(read(fixture_bucket, INFO + "example_rnaseq_software_mqc_versions.yml"))
    assert ("STAR_ALIGN", "samtools", "1.21") in rows
    assert ("Workflow", "Nextflow", "25.04.6") in rows
    assert nf.software_list(rows) == ["example/rnaseq v1.2.0", "fastqc 0.12.1", "Nextflow 25.04.6", "rsem 1.3.1", "samtools 1.21", "star 2.7.11b"]
    assert nf.parse_versions("fastqc: 0.12.1\nmultiqc: '1.25'\n") == [(None, "fastqc", "0.12.1"), (None, "multiqc", "1.25")]


def test_versions_qualified_and_quoted_keys():
    yaml_text = (
        '"NFCORE_RNASEQ:RNASEQ:FASTQC":\n'
        "  fastqc: 0.12.1\n"
        "'NFCORE_RNASEQ:RNASEQ:STAR_ALIGN': # inline comment\n"
        '  samtools: "1.21"\n'
        '  "tool:cli": "1.0:beta # keep hash" # strip comment\n'
        "NFCORE_RNASEQ:RNASEQ:MULTIQC:\n"
        "  multiqc: '1.25' # trailing comment\n"
        "Workflow:\n"
        "  nf-core/rnaseq: v3.14.0\n"
    )
    rows = nf.parse_versions(yaml_text)
    assert rows == [
        ("NFCORE_RNASEQ:RNASEQ:FASTQC", "fastqc", "0.12.1"),
        ("NFCORE_RNASEQ:RNASEQ:STAR_ALIGN", "samtools", "1.21"),
        ("NFCORE_RNASEQ:RNASEQ:STAR_ALIGN", "tool:cli", "1.0:beta # keep hash"),
        ("NFCORE_RNASEQ:RNASEQ:MULTIQC", "multiqc", "1.25"),
        ("Workflow", "nf-core/rnaseq", "v3.14.0"),
    ]
    assert nf.software_list(rows) == [
        "fastqc 0.12.1",
        "multiqc 1.25",
        "nf-core/rnaseq v3.14.0",
        "samtools 1.21",
        "tool:cli 1.0:beta # keep hash",
    ]
    assert nf.parse_versions('"a\\"b:c": "1\\"2"\n\'it\'\'s:key\': \'1\'\'2\'\n') == [
        (None, 'a"b:c', '1"2'),
        (None, "it's:key", "1'2"),
    ]


def test_failure_classes():
    assert nf.failure_class("Job attempt duration exceeded timeout") == "timeout"
    assert nf.failure_class("Process `X` terminated with an error exit status (137)") == "out-of-memory"
    assert nf.failure_class("Process `X` terminated with an error exit status (1)") == "tool-error"
    assert nf.failure_class("Missing output file(s) `*.bam` expected by process `X`") == "missing-output"
    assert nf.failure_class("something new") == "other"
    assert nf.failure_class(None) is None


def test_find_run_folders_in_any_layout(fixture_bucket):
    folders = nf.find_run_folders(fixture_bucket)
    assert [folder.path for folder in folders] == ["demux/2026/run7/", "demux/2026/run8/", "rnaseq/results-1111111/", "rnaseq/results-2222222/"]
    two = folders[3]
    assert [run.stamp for run in two.runs] == ["2026-02-01_09-00-00", "2026-02-02_10-30-00"]
    assert two.runs[0].params is None and two.runs[1].params.endswith("params_2026-02-02_10-30-44.json")
    # A source that is itself a results folder is found at the empty path.
    assert [folder.path for folder in nf.find_run_folders(os.path.join(fixture_bucket, "rnaseq/results-1111111"))] == [""]
    assert nf.find_run_folders(os.path.join(fixture_bucket, "notes")) == []
    assert nf.find_run_folders(fixture_bucket, info_dir="run_info") == []


def test_item_of_a_failed_run(fixture_bucket):
    item = nf.folder_item(nf.find_run_folders(fixture_bucket)[2])
    assert item["path"] == "rnaseq/results-1111111/"
    assert item["description"] == (
        "Latest recorded run sleepy_curie failed on 2026-01-10 after 4h 30m (41 tasks succeeded, 1 failed; 212.4 CPU hours). "
        "It failed in RSEM_CALCULATEEXPRESSION (SAMPLE_B): Job attempt duration exceeded timeout.")
    assert item["tags"] == {}, "facts of a run are attributes: a tag would flow to every folder below"
    assert (item["attributes"]["nextflow.failure"], item["attributes"]["nextflow.failure-basis"]) == ("timeout", "message-pattern")
    assert item["attributes"]["nextflow.version"] == "25.04"
    attributes = item["attributes"]
    assert attributes["nextflow.run-name"] == "sleepy_curie"
    assert attributes["nextflow.duration-s"] == 16230
    assert attributes["nextflow.cpu-hours"] == 212.4
    assert attributes["nextflow.work-dir"] == "s3://example-lab/work/rnaseq/work-1111111/"
    assert attributes["error.task-dir"] == "s3://example-lab/work/rnaseq/work-1111111/39/e227717d851ac8df4dd3f5c2773b6d/"
    assert attributes["error.message"] == "Job attempt duration exceeded timeout"
    assert attributes["nextflow.software-count"] == 6
    assert attributes["description.source"] == "facts"
    assert attributes["params.genome"] == "GRCh38"
    # Nothing outside the allow-list, and nothing shaped like a credential, reaches the item.
    blob = json.dumps(item)
    assert "hook" not in blob and "someone@example.org" not in blob and "params.outdir" not in blob


def test_item_describes_the_latest_of_several_runs(fixture_bucket):
    item = nf.folder_item(nf.find_run_folders(fixture_bucket)[3])
    assert item["attributes"]["nextflow.latest-status"] == "succeeded" and "nextflow.failure" not in item["attributes"]
    assert item["attributes"]["nextflow.run-name"] == "happy_noether"
    assert item["attributes"]["nextflow.runs-recorded"] == 2
    assert item["attributes"]["nextflow.resumed"] is True
    assert "error.process" not in item["attributes"]
    assert item["description"].endswith("2 runs are recorded in this folder; this describes the latest.")


def test_item_from_a_trace_alone(fixture_bucket):
    item = nf.folder_item(nf.find_run_folders(fixture_bucket)[0])
    assert item["tags"] == {} and item["attributes"]["nextflow.latest-status"] == "succeeded"
    assert item["attributes"]["nextflow.status-basis"] == "trace"
    assert item["attributes"]["nextflow.tasks-succeeded"] == 2
    assert item["attributes"]["nextflow.cpu-hours"] == 5.4  # 40 min on 8 CPUs and 2.5 min on 1
    assert item["description"] == "Latest recorded run succeeded on 2026-03-03 (2 tasks succeeded; 5.4 CPU hours)."


def test_items_are_the_same_on_every_run(fixture_bucket):
    first = [nf.folder_item(folder) for folder in nf.find_run_folders(fixture_bucket)]
    second = [nf.folder_item(folder) for folder in nf.find_run_folders(fixture_bucket)]
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


# ---------------------------------------------------------------- outcomes that must not be guessed

REPORT = INFO + "execution_report_2026-01-10_08-00-00.html"
TRACE_HEAD = "task_id\thash\tname\tstatus\texit\trealtime\tcpus\n"


def test_a_failed_report_that_quotes_success_text_is_failed(fixture_bucket):
    markup = read(fixture_bucket, REPORT).replace("Command output:\n  (empty)", "Command output:\n  Workflow execution completed successfully!")
    assert "completed successfully" in markup
    assert nf.parse_report(markup)["status"] == "failed"
    escaped = markup.replace("Workflow execution completed successfully!", '&lt;div class="alert alert-success"&gt; Workflow execution completed successfully!')
    assert nf.parse_report(escaped)["status"] == "failed"


def test_the_three_banners_nextflow_writes():
    page = '<h2><samp>[x]</samp> </h2>\n<div class="alert alert-%s mb-4">\n %s\n</div>' + "x" * 3000
    assert nf.parse_report(page % ("success", "Workflow execution completed successfully!"))["status"] == "succeeded"
    assert nf.parse_report(page % ("warning", "Workflow execution completed successfully. One or more tasks reported errors"))["status"] == "succeeded"
    assert nf.parse_report(page % ("danger", "<h4>Workflow execution completed unsuccessfully!</h4>"))["status"] == "failed"
    assert nf.parse_report("<p>completed successfully</p>" + "x" * 3000)["status"] == "unknown"


def trace_only(tmp_path, body, name="execution_trace_2026-05-01_10-00-00.txt"):
    info = tmp_path / "run" / "pipeline_info"
    info.mkdir(parents=True)
    (info / name).write_text(body)
    return nf.folder_item(nf.find_run_folders(str(tmp_path))[0])


def test_a_trace_of_aborted_tasks_is_a_failed_run(tmp_path):
    item = trace_only(tmp_path, TRACE_HEAD + "1\tab/cdef01\tALIGN (S1)\tABORTED\t-\t10s\t2\n")
    assert item["attributes"]["nextflow.latest-status"] == "failed"
    assert item["attributes"]["nextflow.tasks-failed"] == 1 and item["attributes"]["nextflow.latest-status"] == "failed"


def test_a_trace_with_unfinished_tasks_has_no_outcome(tmp_path):
    item = trace_only(tmp_path, TRACE_HEAD + "1\tab/cdef01\tQC (S1)\tCOMPLETED\t0\t10s\t2\n2\tab/cdef02\tALIGN (S1)\tRUNNING\t-\t-\t2\n")
    assert "nextflow.failure" not in item["attributes"]
    assert item["attributes"]["nextflow.latest-status"] == "unknown"
    assert "its outcome is not recorded" in item["description"]


def test_trace_skips_blank_lines_and_iec_sizes(tmp_path):
    body = TRACE_HEAD + "1\tab/cdef01\tQC (S1)\tCOMPLETED\t0\t10s\t2\n\n"
    tasks = nf.parse_trace(body)
    assert len(tasks) == 1
    assert nf.nbytes("2.5 GiB") == int(2.5 * (1 << 30))
    assert nf.nbytes("512 KiB") == 512 * (1 << 10)
    item = trace_only(tmp_path, body)
    assert item["attributes"]["nextflow.latest-status"] == "succeeded"


def test_a_file_that_is_not_a_trace_has_no_outcome(tmp_path):
    with pytest.raises(ValueError):
        nf.parse_trace("some\tother\ttable\n1\t2\t3\n")
    item = trace_only(tmp_path, "some\tother\ttable\n1\t2\t3\n")
    assert item["attributes"]["nextflow.latest-status"] == "unknown"


# ---------------------------------------------------------------- which files are one launch

def info_folder(tmp_path, fixture_bucket, files):
    """A run-information folder holding copies of fixture files under other names: {new name: fixture file}."""
    info = tmp_path / "run" / "pipeline_info"
    info.mkdir(parents=True)
    for name, source in files.items():
        (info / name).write_text(read(fixture_bucket, source) if source else "")
    return nf.find_run_folders(str(tmp_path))[0]


FAILED_REPORT, FAILED_TRACE = REPORT, INFO + "execution_trace_2026-01-10_08-00-00.txt"
GOOD_REPORT = "rnaseq/results-2222222/pipeline_info/execution_report_2026-02-02_10-30-00.html"
VERSIONS = INFO + "example_rnaseq_software_mqc_versions.yml"


def test_untimed_report_and_trace_are_one_launch_dated_by_the_report(tmp_path, fixture_bucket):
    folder = info_folder(tmp_path, fixture_bucket, {"execution_report.html": FAILED_REPORT, "execution_trace.txt": FAILED_TRACE})
    assert len(folder.runs) == 1 and folder.order_certain
    run = folder.runs[0]
    assert (run.stamp, run.basis) == ("2026-01-10_08-00-12", "report") and run.report and run.trace
    item = nf.folder_item(folder)
    assert item["attributes"]["nextflow.launch-time-basis"] == "report" and item["attributes"]["nextflow.runs-recorded"] == 1


def test_modification_times_never_order_or_join_files(tmp_path, fixture_bucket):
    import os
    folder_files = {"execution_report_2026-02-02_10-30-00.html": GOOD_REPORT, "execution_report.html": FAILED_REPORT}
    first = info_folder(tmp_path / "a", fixture_bucket, folder_files)
    second = info_folder(tmp_path / "b", fixture_bucket, folder_files)
    newest = os.path.join(second.info_dir, "execution_report.html")
    os.utime(newest, (4102444800, 4102444800))  # a copy made in 2100 is not a later run
    second = nf.find_run_folders(str(tmp_path / "b"))[0]
    assert [run.stamp for run in first.runs] == [run.stamp for run in second.runs] == ["2026-01-10_08-00-12", "2026-02-02_10-30-00"]
    assert nf.folder_item(second)["attributes"]["nextflow.run-name"] == "happy_noether"


def test_a_launch_without_any_time_makes_the_latest_uncertain(tmp_path, fixture_bucket):
    folder = info_folder(tmp_path, fixture_bucket, {"execution_report_2026-02-02_10-30-00.html": GOOD_REPORT, "execution_trace.txt": FAILED_TRACE})
    assert len(folder.runs) == 2 and not folder.order_certain and folder.runs[0].basis == "unknown"
    item = nf.folder_item(folder)
    assert item["attributes"]["nextflow.latest-uncertain"] is True
    assert "which is the latest is not certain" in item["description"]


def test_an_invalid_time_stamp_in_a_name_is_no_time_stamp():
    assert nf.file_stamp("execution_trace_2026-13-45_99-00-00.txt") is None
    assert nf.file_stamp("execution_trace_2026-01-10_08-00-00.txt") == "2026-01-10_08-00-00"


def test_versions_are_the_folders_unless_the_name_says_whose(tmp_path, fixture_bucket):
    two_runs = {"execution_report_2026-01-10_08-00-00.html": FAILED_REPORT, "execution_report_2026-02-02_10-30-00.html": GOOD_REPORT}
    shared = nf.folder_item(info_folder(tmp_path / "a", fixture_bucket, {**two_runs, "software_versions.yml": VERSIONS}))
    assert shared["attributes"]["nextflow.software-basis"] == "folder"
    named = nf.folder_item(info_folder(tmp_path / "b", fixture_bucket, {**two_runs, "versions_2026-02-02_10-30-00.yml": VERSIONS, "versions_2026-01-10_08-00-00.yml": VERSIONS}))
    assert named["attributes"]["nextflow.software-basis"] == "latest-run"
    unclear = nf.folder_item(info_folder(tmp_path / "c", fixture_bucket, {**two_runs, "a_versions.yml": VERSIONS, "b_versions.yml": VERSIONS}))
    assert "nextflow.software" not in unclear["attributes"], "two versions files and nothing to say which is the latest run's"


# ---------------------------------------------------------------- nf-core pipelines, from the run's own files

def nf_core_folder(fixture_bucket):
    import os
    return nf.find_run_folders(os.path.join(os.path.dirname(fixture_bucket), "nf-core-bucket"))[0]


def test_nf_core_pipeline_and_release_come_from_the_report_and_versions(fixture_bucket):
    folder = nf_core_folder(fixture_bucket)
    assert folder.path == "project-a/rnaseq-2026-04/", "nothing in the folder's name says rnaseq 3.14.0"
    item = nf.folder_item(folder, nf_core=True)
    assert item["tags"]["nf-core.pipeline"] == "rnaseq" and item["tags"]["nf-core.release"] == "rnaseq@3.14.0" and item["tags"]["nf-core.ref"] == "release"
    assert item["attributes"]["nf-core.docs-url"] == "https://nf-co.re/rnaseq/3.14.0/docs/output"
    assert "nf-core.pipeline" not in nf.folder_item(folder)["tags"], "only when asked for"
    assert "nf-core.pipeline" not in nf.folder_item(nf.find_run_folders(fixture_bucket)[2], nf_core=True)["tags"], "another pipeline is not nf-core's"


def test_nf_core_identity_cases():
    report = {"repository": "https://github.com/nf-core/sarek", "revision": "dev"}
    assert nf.nf_core_identity(report, []) == {"pipeline": "sarek", "ref": "dev"}
    assert nf.nf_core_identity({**report, "revision": "8e730d0199691a880d0b8e9e48da86636eaec504"}, []) == {"pipeline": "sarek", "ref": "commit"}
    assert nf.nf_core_identity({}, [("Workflow", "nf-core/mag", "v3.0.1")]) == {"pipeline": "mag", "ref": "release", "version": "3.0.1"}
    assert nf.nf_core_identity({}, [("Workflow", "nf-core/mag", "v3.1.0dev")]) == {"pipeline": "mag", "ref": "dev"}
    assert nf.nf_core_identity({"repository": "https://github.com/example/rnaseq", "revision": "1.0.0"}, []) == {}
