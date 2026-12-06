# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Role task files are reused through include_role tasks_from by other roles and playbooks.

A parent-relative include_tasks path resolves against the calling playbook in that case,
so role task files must address files outside their own directory through role_path.
"""

import re
from pathlib import Path

ROLES = Path(__file__).resolve().parents[1] / "roles"
PARENT_INCLUDE = re.compile(r"(include|import)_tasks:\s*[\"']?\.\./")


def test_role_tasks_never_include_parent_relative_paths() -> None:
    offenders = [
        f"{path.relative_to(ROLES)}:{number}"
        for path in sorted(ROLES.glob("*/tasks/**/*.yml"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if PARENT_INCLUDE.search(line)
    ]
    assert offenders == []
