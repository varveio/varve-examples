"""Test setup for the showcase's record tools: import path, fixture files, a varve binary."""
import os
import shutil
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "megatests"))


@pytest.fixture
def varve_bin(monkeypatch):
    """The varve binary to test with. Skips the test when there is none."""
    binary = os.environ.get("VARVE_BIN") or shutil.which("varve")
    if not binary:
        pytest.skip("no varve binary: set VARVE_BIN")
    monkeypatch.setenv("VARVE_BIN", binary)
    return binary
