"""The shell's own tests run the demo app beside this file, through the same
fixtures every real app uses.

SQLite unless told otherwise:

    APPCORE_TEST_DB=postgres PGHOST=localhost PGPORT=5432 \\
    PGDATABASE=appcore_test PGUSER=postgres PGPASSWORD=postgres pytest
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
# Before anything is imported: `appcore.config` reads it as it is.
os.environ["APP_CONFIG_FILE"] = str(HERE / "config.test.yaml")

from appcore.shell.testing import prepare  # noqa: E402

prepare("APPCORE_TEST_DB")

import an_app  # noqa: E402
import pytest  # noqa: E402
from demo import main as demo_main  # noqa: E402

from appcore.shell.testing.fixtures import *  # noqa: E402, F403


@pytest.fixture(scope="session")
def app_shell():
    return demo_main.shell


@pytest.fixture
def main_module(shell):
    return demo_main


@pytest.fixture
def root(tmp_path, app_shell) -> Path:
    """A repository like an app's, with nothing wrong in it."""
    return an_app.build(tmp_path, app_shell)
