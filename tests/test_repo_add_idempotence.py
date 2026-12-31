# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A repeat repo_add run on Debian must report no change once the repository is in place."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PRESENT = ROOT / "roles/repo_add/tasks/platform/debian/present.yml"

# Tasks that only touch the per-run scratch key, never the host's apt configuration.
SCRATCH_TASKS = (
    "Download raw GPG or ASC key to temporary path",
    "Copy local repository signing key to temporary path",
    "Normalize repository signing key to requested format",
    "Clean up temporary signing key files",
)
# Tasks that change apt configuration report their real result, and keep what was there; set_up.yml lets apt read it.
MANAGED_TASKS = (
    "Install repository signing key",
    "Configure Debian Legacy One-Line Repository",
    "Execute modern DEB822 deployment workflow",
)


def tasks() -> dict[str, dict]:
    return {task["name"]: task for task in yaml.safe_load(PRESENT.read_text(encoding="utf-8"))}


def test_scratch_key_tasks_report_no_change() -> None:
    by_name = tasks()
    for name in SCRATCH_TASKS:
        assert by_name[name].get("changed_when") is False, name


def test_apt_configuration_tasks_still_report_changes() -> None:
    by_name = tasks()
    for name in MANAGED_TASKS:
        assert "changed_when" not in by_name[name], name
        module = by_name[name].get("ansible.builtin.copy") or by_name[name]["ansible.builtin.template"]
        assert module["backup"] is True and by_name[name]["register"], name
