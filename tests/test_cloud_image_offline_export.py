# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Test the offline image export without booting or modifying any real image."""

import hashlib
import json
import os
import runpy
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import yaml

ROLE = Path(__file__).resolve().parents[1] / "roles/cloud_image"
MODULE = runpy.run_path(str(ROLE / "files/export_baseline.py"))
BASELINE = b"Package: example-package\nStatus: install ok installed\nArchitecture: amd64\nVersion: 1\n\n"


@pytest.mark.parametrize(
    "mode", ["valid", "backing", "encrypted", "release", "bad_baseline"]
)
def test_read_only_image_inspection(mode: str) -> None:
    image = Path("/var/lib/libvirt/images/example.img")
    calls: list[tuple[str, ...]] = []

    def fake(*args: str) -> bytes:
        calls.append(args)
        if args[0] == "/usr/bin/qemu-img":
            info: dict[str, Any] = {"format": "qcow2"}
            if mode == "backing":
                info["backing-filename"] = "/tmp/other"
            if mode == "encrypted":
                info["encrypted"] = True
            return json.dumps(info).encode()
        assert args[:7] == (
            "/usr/bin/guestfish",
            "--ro",
            "--format=qcow2",
            "-a",
            str(image),
            "-i",
            "cat",
        )
        if args[-1] == "/etc/os-release":
            return (
                b'ID=ubuntu\nVERSION_ID="24.04"\n'
                if mode == "release"
                else b'ID=ubuntu\nVERSION_ID="22.04"\n'
            )
        assert args[-1] == "/var/lib/dpkg/status"
        return b"invalid" if mode == "bad_baseline" else BASELINE

    with patch.dict(MODULE["inspect_image"].__globals__, {"run": fake}):
        if mode == "valid":
            assert MODULE["inspect_image"](image) == BASELINE
            assert len(calls) == 3
        else:
            with pytest.raises(ValueError):
                MODULE["inspect_image"](image)


def test_exclusive_publication_and_no_replacement(tmp_path: Path) -> None:
    tmp_path.chmod(0o700)
    uid = os.getuid()
    gid = os.getgid()
    # Owner privileges are mocked only for synthetic files in this test.
    with patch("os.fchown"):
        fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            sha = hashlib.sha256(BASELINE).hexdigest()
            assert MODULE["publish"](fd, "baseline", BASELINE, sha, (uid, gid))
            assert not MODULE["publish"](fd, "baseline", BASELINE, sha, (uid, gid))
            assert (tmp_path / "baseline").stat().st_mode & 0o777 == 0o600
            with pytest.raises(ValueError, match="no overwrite"):
                MODULE["publish"](fd, "baseline", b"different", "0" * 64, (uid, gid))
            assert (tmp_path / "baseline").read_bytes() == BASELINE
        finally:
            os.close(fd)


def test_symlink_and_bad_digest_rejected(tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.write_text("preserve")
    (tmp_path / "baseline").symlink_to(other)
    fd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with pytest.raises(OSError):
            MODULE["publish"](
                fd, "baseline", BASELINE, "0" * 64, (os.getuid(), os.getgid())
            )
        with pytest.raises(ValueError, match="digest changed"):
            MODULE["publish"](fd, "new", BASELINE, "0" * 64, (os.getuid(), os.getgid()))
        assert not (tmp_path / "new").exists()
        assert other.read_text() == "preserve"
    finally:
        os.close(fd)


def test_export_is_optional_local_and_after_signed_image() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["cloud_image_export_offline"] is False
    assert defaults["cloud_image_offline_workspace"] == ""
    tasks = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert tasks[1]["ansible.builtin.include_tasks"] == "state/install.yml"
    assert tasks[2]["ansible.builtin.include_tasks"] == "state/export_offline.yml"
    assert "not ansible_check_mode" in tasks[2]["when"]
    export = yaml.safe_load((ROLE / "tasks/state/export_offline.yml").read_text())
    assert export[0]["become"] is False
    assert export[1]["become"] is False
    assert export[2]["become"] is True
    assert (
        "{{ cloud_image_verified_sha256 }}"
        in export[2]["ansible.builtin.command"]["argv"]
    )
