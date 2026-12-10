"""Shared test setup: the fixture bucket and a Varve binary that cannot reach a cloud."""
import os
import shutil
import stat
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

FIXTURE = os.path.join(HERE, "fixtures", "bucket")

#: Environment for every varve call in the tests: no credentials, no metadata service, a dead proxy.
OFFLINE = {
    "AWS_SHARED_CREDENTIALS_FILE": os.devnull,
    "AWS_CONFIG_FILE": os.devnull,
    "AWS_EC2_METADATA_DISABLED": "true",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "HTTP_PROXY": "http://127.0.0.1:9",
}


@pytest.fixture
def fixture_bucket():
    return FIXTURE


@pytest.fixture
def varve(tmp_path, monkeypatch):
    """A varve command with a record of its own. Skips the test when no binary is available."""
    binary = os.environ.get("VARVE_BIN") or shutil.which("varve")
    if not binary:
        pytest.skip("no varve binary: set VARVE_BIN")
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "AWS_CA_BUNDLE"):
        monkeypatch.delenv(name, raising=False)
    for name, value in OFFLINE.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("VARVE_HOME", str(tmp_path / "varve-home"))
    wrapper = tmp_path / "varve"
    wrapper.write_text(f'#!/bin/sh\nexec "{binary}" "$@"\n')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VARVE_BIN", str(wrapper))
    return str(wrapper)
