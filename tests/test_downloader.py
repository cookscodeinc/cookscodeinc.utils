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


def rules() -> list[str]:
    (check,) = [
        t
        for t in yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        if "ansible.builtin.assert" in t
    ]
    return check["ansible.builtin.assert"]["that"]


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ("https://example.com/a.iso", True),
        ("http://127.0.0.1:3300/api/packages/o/generic/p/1/a.iso", True),
        ("http://localhost/a.iso", True),
        ("http://example.com/a.iso", False),
        ("http://127.0.0.1.example.com/a.iso", False),
    ],
)
def test_plain_http_only_on_loopback(url: str, allowed: bool) -> None:
    (rule,) = [r for r in rules() if "downloader_url is match" in r]
    patterns = re.findall(r"match\('([^']+)'\)", rule)
    assert any(re.match(p, url) for p in patterns) is allowed


def test_the_login_is_optional_paired_and_never_logged() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["downloader_url_username"] == ""
    assert defaults["downloader_url_password_file"] == ""
    assert any("downloader_url_username | length > 0) ==" in r for r in rules())
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    (read,) = [t for t in tasks if "ansible.builtin.slurp" in t]
    (fetch,) = [t for t in tasks if "ansible.builtin.get_url" in t]
    assert read["no_log"] is True
    assert fetch["no_log"] == "{{ downloader_url_username | length > 0 }}"
    assert fetch["ansible.builtin.get_url"]["force_basic_auth"] == (
        "{{ downloader_url_username | length > 0 }}"
    )
