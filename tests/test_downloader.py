# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""roles/downloader (moved from iso_downloader): one pinned file, .iso or .msi, over HTTPS with a SHA-256."""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/downloader"


def filename_rule() -> re.Pattern[str]:
    (check,) = [
        t
        for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        if "ansible.builtin.assert" in t
    ]
    rule = next(
        r
        for r in check["ansible.builtin.assert"]["that"]
        if r.startswith("downloader_filename")
    )
    return re.compile(re.search(r"match\('(.+)'\)", rule).group(1))


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("windows-11.iso", True),
        ("OpenSSH-Win64-v10.4.0.0.msi", True),
        ("installer.exe", False),
        ("archive.zip", False),
        ("../escape.msi", False),
        (".hidden.iso", False),
    ],
)
def test_iso_and_msi_files_only(name: str, allowed: bool) -> None:
    assert bool(filename_rule().match(name)) is allowed


def test_the_old_role_is_moved_not_kept() -> None:
    assert not (ROOT / "roles/iso_downloader").exists()
    text = " ".join(p.read_text() for p in ROLE.rglob("*") if p.is_file())
    assert "iso_downloader" not in text.replace("Moved from `iso_downloader`", "")


def test_https_and_a_pinned_digest_are_still_required() -> None:
    (check,) = [
        t
        for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        if "ansible.builtin.assert" in t
    ]
    rules = " ".join(check["ansible.builtin.assert"]["that"])
    assert "^https://" in rules and "{64}" in rules
