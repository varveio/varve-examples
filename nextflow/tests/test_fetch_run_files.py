"""The copy command includes only run files and never runs without an s3:// source."""
import fetch_run_files


def test_sync_command_excludes_everything_but_run_files():
    command = fetch_run_files.sync_command("s3://example-lab/results/", "/tmp/run-files", extra=["--profile", "lab"])
    assert command[:8] == ["aws", "s3", "sync", "s3://example-lab/results/", "/tmp/run-files", "--only-show-errors", "--exclude", "*"]
    included = [command[index + 1] for index, word in enumerate(command) if word == "--include"]
    assert "*/pipeline_info/*report*.html" in included and "pipeline_info/params*.json" in included
    assert all("pipeline_info/" in pattern for pattern in included), "nothing outside a run-information folder is copied"
    assert command[-2:] == ["--profile", "lab"]
    assert "run_info/*trace*.txt" in fetch_run_files.sync_command("s3://b/", "d", info_dir="run_info")


def test_refuses_a_source_that_is_not_s3(capsys):
    assert fetch_run_files.main(["/local/folder", "/tmp/x"]) == 2
    assert fetch_run_files.main(["s3://example-lab/results/", "/tmp/x", "--print"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("aws s3 sync s3://example-lab/results/ /tmp/x")
    assert "--exclude '*' --include '*/pipeline_info/*report*.html'" in printed, "every pattern is quoted, so a shell cannot expand it"


def test_refuses_flags_that_could_change_what_is_copied(capsys):
    assert fetch_run_files.main(["s3://b/p/", "/tmp/x", "--print", "--include", "*"]) == 2
    assert fetch_run_files.main(["s3://b/p/", "/tmp/x", "--print", "--delete"]) == 2
    assert fetch_run_files.main(["s3://b/p/", "/tmp/x", "--print", "--info-dir", "../*"]) == 2
    assert fetch_run_files.main(["s3://b/p/", "/tmp/my files", "--print", "--profile", "lab"]) == 0
    assert "'/tmp/my files'" in capsys.readouterr().out
