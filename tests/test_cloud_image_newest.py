# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""cloud_image_release "newest": the digest comes from the signed list, and only from exactly one line of it."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment

ROLE = Path(__file__).resolve().parents[1] / "roles/cloud_image"
IMAGE = "ubuntu-24.04-server-cloudimg-amd64.img"


def steps() -> list[dict]:
    return yaml.safe_load((ROLE / "tasks/newest.yml").read_text(encoding="utf-8"))


def test_the_signature_is_checked_before_the_list_is_read() -> None:
    names = [task["name"] for task in steps()[1]["block"]]
    assert names.index("Check the signature of the list") < names.index(
        "Read the signed digest"
    )
    argv = steps()[1]["block"][2]["ansible.builtin.command"]["argv"]
    assert argv[0] == "/usr/bin/gpgv" and "{{ cloud_image_list.path }}/key.gpg" in argv


@pytest.mark.parametrize(
    ("lines", "accepted"),
    [
        (
            [
                f"{'a' * 64} *{IMAGE}",
                f"{'b' * 64} *{IMAGE}.manifest",
                f"{'c' * 64} *x-{IMAGE}",
            ],
            True,
        ),
        ([f"{'a' * 64}  {IMAGE}"], True),
        ([f"{'b' * 64} *other.img"], False),
        ([f"{'a' * 64} *{IMAGE}", f"{'b' * 64} *{IMAGE}"], False),
    ],
)
def test_the_digest_is_the_images_own(
    tmp_path: Path, lines: list[str], accepted: bool
) -> None:
    (tmp_path / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    after = steps()[1]["block"][3:]
    show = {"ansible.builtin.debug": {"msg": "digest={{ cloud_image_newest_sha256 }}"}}
    play = {"hosts": "localhost", "gather_facts": False, "tasks": [*after, show]}
    (tmp_path / "play.yml").write_text(yaml.safe_dump([play]), encoding="utf-8")
    settings = {
        "cloud_image_list": {"path": str(tmp_path)},
        "cloud_image_filename": IMAGE,
    }
    argv = [
        str(Path(sys.executable).parent / "ansible-playbook"),
        "-i",
        "localhost,",
        "-c",
        "local",
    ]
    argv += [str(tmp_path / "play.yml"), "-e", json.dumps(settings)]
    env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(tmp_path / "tmp"), LC_ALL="C.UTF-8")
    done = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert (done.returncode == 0) is accepted, done.stdout[-2000:]
    assert (f"digest={'a' * 64}" in done.stdout) is accepted


def test_the_newest_image_has_a_folder_named_by_its_digest() -> None:
    values = yaml.safe_load((ROLE / "vars/main.yml").read_text(encoding="utf-8"))
    context = values | {"cloud_image_ubuntu_version": "24.04", "cloud_image_release": "newest", "cloud_image_newest_sha256": "a1" * 32,
                        "cloud_image_sha256": "", "cloud_image_source": "https://mirror.example.com/ubuntu/"}  # fmt: skip

    def value(name: str) -> str:
        return Environment().from_string(values[name]).render(context)

    context["cloud_image_digest"] = value("cloud_image_digest")
    assert context["cloud_image_digest"] == "a1" * 32
    context["cloud_image_filename"] = IMAGE
    assert (
        value("cloud_image_directory")
        == "/var/lib/libvirt/images/ubuntu-noble-a1a1a1a1a1a1"
    )
    assert (
        value("cloud_image_base_url")
        == "https://mirror.example.com/ubuntu/noble/release"
    )


def every_fetch() -> list[dict]:
    install = yaml.safe_load(
        (ROLE / "tasks/state/install.yml").read_text(encoding="utf-8")
    )
    blocks = [task for task in (*steps(), *install) if "block" in task]
    return [
        (block, task)
        for block in blocks
        for task in block["block"]
        if "ansible.builtin.get_url" in task
    ]


def test_every_file_is_fetched_from_the_source_and_through_the_proxy() -> None:
    assert len(every_fetch()) == 3
    for block, task in every_fetch():
        fetch = task["ansible.builtin.get_url"]
        assert fetch["url"].startswith("{{ cloud_image_base_url }}/"), task["name"]
        assert fetch["use_proxy"] == "{{ cloud_image_proxy | length > 0 }}", task[
            "name"
        ]
        assert block["environment"] == "{{ cloud_image_environment }}", task["name"]


def test_a_list_is_read_from_a_folder_on_the_host(tmp_path: Path) -> None:
    """cloud_image_source as file:///: the real fetch of the lists, with the role's own defaults and variables."""
    folder = tmp_path / "images/noble/release"
    folder.mkdir(parents=True)
    for name in ("SHA256SUMS", "SHA256SUMS.gpg"):
        (folder / name).write_text(name, encoding="utf-8")
    (tmp_path / "to").mkdir()
    fetch = steps()[1]["block"][0]
    play = {
        "hosts": "localhost",
        "gather_facts": False,
        "environment": steps()[1]["environment"],
        "vars_files": [str(ROLE / "defaults/main.yml"), str(ROLE / "vars/main.yml")],
        "tasks": [fetch],
    }
    (tmp_path / "play.yml").write_text(yaml.safe_dump([play]), encoding="utf-8")
    settings = {
        "cloud_image_source": f"file://{tmp_path}/images",
        "cloud_image_release": "newest",
    }
    settings |= {"cloud_image_list": {"path": str(tmp_path / "to")}}
    argv = [
        str(Path(sys.executable).parent / "ansible-playbook"),
        "-i",
        "localhost,",
        "-c",
        "local",
    ]
    argv += [str(tmp_path / "play.yml"), "-e", json.dumps(settings)]
    env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(tmp_path / "tmp"), LC_ALL="C.UTF-8")
    done = subprocess.run(argv, capture_output=True, text=True, check=False, env=env)
    assert done.returncode == 0, done.stdout[-2000:]
    assert (tmp_path / "to/SHA256SUMS.gpg").read_text(
        encoding="utf-8"
    ) == "SHA256SUMS.gpg"
