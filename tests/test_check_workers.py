# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The check may run several test files at once, but never the tests of one file on two workers."""

import shlex
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_the_check_keeps_each_test_file_whole_on_one_worker() -> None:
    # Without it the tests that share one run of a role make it again on every worker: the check only gets slower,
    # and nothing else would notice.
    workflow = yaml.safe_load(
        (ROOT / ".forgejo/workflows/native-quality.yml").read_text(encoding="utf-8")
    )
    (command,) = [
        line.strip()
        for step in workflow["jobs"]["quality"]["steps"]
        for line in step["run"].splitlines()
        if "make" in line.split() and line.split()[-1] == "test"
    ]
    words = shlex.split(command)
    # The whole suite: the plain target, and nothing beside it but the choice of a Python.
    make = words[words.index("make") :]
    assert [word for word in make if not word.startswith("PYTHON_CMD=")] == [
        "make",
        "CI=1",
        "test",
    ]
    (options,) = [
        word.removeprefix("PYTEST_ADDOPTS=").split()
        for word in words
        if word.startswith("PYTEST_ADDOPTS=")
    ]
    assert options == ["-n", "2", "--dist", "loadfile"]
