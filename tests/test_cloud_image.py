# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise the actual signed image manifest and publication contract."""

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROLE = Path(__file__).resolve().parents[1] / "roles/cloud_image"
TASKS = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())[2]["block"]
NAME = "ubuntu-24.04-server-cloudimg-amd64.img"
DIGEST = "a" * 64


@pytest.mark.parametrize(
    ("manifest", "accepted"),
    [
        (f"{DIGEST} *{NAME}\n", True),
        (f"{DIGEST}  ./{NAME}\n", True),
        (f"{'b' * 64} *{NAME}\n", False),
        (f"{DIGEST} *{NAME}.other\n", False),
        (f"{DIGEST} *{NAME}\n{DIGEST} *{NAME}\n", False),
        (f"{DIGEST} *../{NAME}\n", False),
    ],
)
def test_manifest_parser(tmp_path: Path, manifest: str, accepted: bool) -> None:
    """Run the exact parser against a synthetic signed-manifest payload."""
    path = tmp_path / "SHA256SUMS"
    path.write_text(manifest)
    source = TASKS[3]["ansible.builtin.command"]["argv"][2]
    result = subprocess.run(
        [sys.executable, "-c", source, str(path), NAME, DIGEST],
        check=False,
        capture_output=True,
    )
    assert (result.returncode == 0) is accepted


def test_signature_precedes_download_and_publication() -> None:
    """Require both signature and pinned checksum before publication."""
    verify = TASKS[2]["ansible.builtin.command"]["argv"]
    assert verify[0] == "/usr/bin/gpgv"
    assert "--keyring" in verify
    assert "{{ cloud_image_verification.path }}/key.gpg" in verify
    download = TASKS[4]["ansible.builtin.get_url"]
    assert download["checksum"] == "sha256:{{ cloud_image_digest }}"
    assert download["validate_certs"] is True
    publish = TASKS[5]["ansible.builtin.command"]["argv"]
    assert publish[:3] == ["/usr/bin/ln", "-T", "--"]
    assert "-f" not in publish


@pytest.mark.parametrize(
    ("version", "series"), [("22.04", "jammy"), ("24.04", "noble")]
)
def test_image_series_mapping(version: str, series: str) -> None:
    values = yaml.safe_load((ROLE / "vars/main.yml").read_text())
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["cloud_image_ubuntu_version"] == "24.04"
    context = dict(
        defaults | values,
        cloud_image_ubuntu_version=version,
        cloud_image_release="20261109",
    )
    env = Environment(undefined=StrictUndefined, autoescape=False)
    for key, expected in (
        ("cloud_image_filename", f"ubuntu-{version}-server-cloudimg-amd64.img"),
        ("cloud_image_directory", f"/var/lib/libvirt/images/ubuntu-{series}-20261109"),
        (
            "cloud_image_base_url",
            f"https://cloud-images.ubuntu.com/releases/{series}/release-20261109",
        ),
    ):
        assert env.from_string(values[key]).render(**context) == expected


def test_the_key_the_role_brings_is_the_one_ubuntu_names() -> None:
    key = (ROLE / "files/ubuntu-cloudimage-key.gpg").read_bytes()
    end = 3 + int.from_bytes(key[1:3], "big")
    fingerprint = hashlib.sha1(key[:end], usedforsecurity=False).hexdigest().upper()
    assert key[0] == 0x99  # a public key with a length of two bytes
    assert fingerprint == "D2EB44626FDDC30B513D5BB71A5D6C4C7DB87C81"
    # Behind it only its name (54 bytes) and its own signature: no second key.
    assert (key[end], key[end + 54], len(key)) == (0xB4, 0x89, end + 54 + 570)
    note = (ROLE / "files/ubuntu-cloudimage-key.md").read_text(encoding="utf-8")
    assert fingerprint in note.replace(" ", "")
