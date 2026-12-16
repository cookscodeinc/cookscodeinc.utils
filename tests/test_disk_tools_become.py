# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The disk tools read and write the root-only backup folder (disk_image creates it 0700), so every task that touches
files there runs with become. Found in the owner's first real run (2026-12-16): the wipe's record search ran without
become and saw no records in /backups/disk-images. The end-to-end tests run as the folder's owner, so this static
check is what guards it."""

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FILE_MODULES = ("find", "slurp", "stat", "copy", "file")
NESTED = ("block", "rescue", "always")


def file_tasks(node: Any, inherited: bool = False):
    """Yield (task, has become) for each file-touching task, with block-level become inherited."""
    for task in node or []:
        become = bool(task.get("become", inherited))
        for key in NESTED:
            if key in task:
                yield from file_tasks(task[key], become)
        names = [key.split(".")[-1] for key in task if key.startswith(("ansible.builtin.", "ansible.posix."))]
        if any(name in FILE_MODULES for name in names):
            yield task, become


@pytest.mark.parametrize("path", ["roles/filesystem/tasks/wipe.yml", "roles/disk_image/tasks/main.yml"])
def test_every_task_touching_the_backup_folder_runs_with_become(path: str) -> None:
    tasks = list(file_tasks(yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))))
    assert tasks, path
    missing = [task.get("name") for task, become in tasks if not become]
    assert not missing, f"{path}: these read or write the root-only backup folder without become: {missing}"
