# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The collection names no one's own site: it is for anyone to reuse (decided).

Host names, domains, user names, home network addresses and personal project names belong in the site's own
configuration repository (for the reference site, jcook3701/ansible-config), never here: not in a role, play,
test, doc, diagram or changelog fragment. Examples use neutral placeholders such as ``host.example.invalid``,
``example.com``, ``192.0.2.0/24``, ``example-app`` and ``owner``.
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
OWNER_VALUES = re.compile(
    r"server1|server2|example\.com|\bjcook\b|192.0.2.25\b|cook-?family-?comedy|exampleapp"
    r"|jcook3701_proxy",
    re.IGNORECASE,
)
# Generated history, and files that hold this list themselves.
NEVER_SCANNED = {
    "changelogs/changelog.yaml",
    "tests/test_no_owner_values.py",
    "tests/test_storage_layout.py",
}
# Still carrying an owner value in working code; each needs its site value in the site's configuration first.
PENDING = {
    ".forgejo/workflows/cla.yml",  # the Forgejo-to-GitHub account map of the CLA check, shared by every repository; moves to a site setting
}


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [name for name in out.splitlines() if name not in NEVER_SCANNED]


def text(name: str) -> str:
    try:
        return (ROOT / name).read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
        return ""


def test_no_owner_values_outside_the_pending_list() -> None:
    found = {
        name: sorted({m.group(0) for m in OWNER_VALUES.finditer(text(name))})
        for name in tracked()
        if name not in PENDING and OWNER_VALUES.search(text(name))
    }
    assert not found, f"owner-specific values belong in the site's configuration, not here: {found}"


@pytest.mark.parametrize("name", sorted(PENDING) or ["(none)"])
def test_the_pending_list_only_holds_files_that_still_need_it(name: str) -> None:
    if name == "(none)":
        return
    assert OWNER_VALUES.search(text(name)), f"{name} is clean now: take it off PENDING"
