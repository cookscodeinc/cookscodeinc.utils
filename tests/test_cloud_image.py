# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise the actual signed image manifest and publication contract."""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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
    source = TASKS[2]["ansible.builtin.command"]["argv"][2]
    result = subprocess.run(
        [sys.executable, "-c", source, str(path), NAME, DIGEST],
        check=False,
        capture_output=True,
    )
    assert (result.returncode == 0) is accepted


def test_signature_precedes_download_and_publication() -> None:
    """Require both signature and pinned checksum before publication."""
    verify = TASKS[1]["ansible.builtin.command"]["argv"]
    assert verify[0] == "/usr/bin/gpgv"
    assert "--keyring" in verify
    assert "{{ cloud_image_keyring }}" in verify
    download = TASKS[3]["ansible.builtin.get_url"]
    assert download["checksum"] == "sha256:{{ cloud_image_sha256 }}"
    assert download["validate_certs"] is True
    publish = TASKS[4]["ansible.builtin.command"]["argv"]
    assert publish[:3] == ["/usr/bin/ln", "-T", "--"]
    assert "-f" not in publish
