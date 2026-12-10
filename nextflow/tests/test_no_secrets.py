"""Nothing in this example's own files is shaped like a real credential or a private path."""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.dirname(HERE)

#: Values, not names: a real webhook address, token, key or a developer's home path.
VALUES = re.compile(
    rb"hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/]{8,}|xox[abeoprs]-[0-9A-Za-z-]{10,}"
    rb"|(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])|gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,}"
    rb"|-----BEGIN [A-Z ]*PRIVATE KEY-----|X-Amz-Signature=[0-9a-f]{16,}|(?<![A-Za-z0-9.])/(?:home|Users)/[A-Za-z0-9._-]+/")


def test_no_file_of_the_example_holds_a_credential_or_a_private_path():
    hits = []
    for current, names, files in os.walk(EXAMPLE):
        names[:] = [name for name in names if name not in ("__pycache__", ".pytest_cache", ".ruff_cache")]
        for name in files:
            path = os.path.join(current, name)
            with open(path, "rb") as handle:
                if VALUES.search(handle.read()):
                    hits.append(os.path.relpath(path, EXAMPLE))
    assert hits == []
