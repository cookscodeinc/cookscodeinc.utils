# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Protect the guest creation boundary and fixture identity."""

import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROLE = Path(__file__).resolve().parents[1] / "roles/libvirt_guest"


def test_guest_creation_is_opt_in() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["libvirt_guest_create_approved"] is False
    assert defaults["libvirt_guest_network"] == ""
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert main[1]["when"] == [
        "libvirt_guest_create_approved | bool",
        "not ansible_check_mode",
    ]


def test_guest_uses_explicit_network_and_no_host_devices() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    argv = tasks[-1]["ansible.builtin.command"]["argv"]
    assert argv[0] == "virt-install"
    assert "--cloud-init" in argv
    assert "--network" in argv
    assert "'none'" in argv[argv.index("--network") + 1]
    for forbidden in ("--autostart", "--hostdev", "--filesystem", "--redirdev"):
        assert forbidden not in argv


def test_fixture_cloud_init_uses_key_only() -> None:
    environment = Environment(undefined=StrictUndefined, autoescape=False)
    environment.filters["to_json"] = json.dumps
    key = "ssh-ed25519 " + "A" * 68
    template = environment.from_string(
        (ROLE / "templates/user-data.yml.j2").read_text()
    )
    rendered = yaml.safe_load(template.render(libvirt_guest_ssh_public_key=key))
    assert rendered["disable_root"] is True
    assert rendered["ssh_pwauth"] is False
    assert rendered["users"][0]["lock_passwd"] is True
    assert rendered["users"][0]["ssh_authorized_keys"] == [key]
    assert "passwd" not in rendered["users"][0]
    assert len(rendered["users"]) == 1
    assert rendered["users"][0]["name"] == "fixture-admin"
    assert "groups" not in rendered["users"][0]
    assert "primary_group" not in rendered["users"][0]


@pytest.mark.parametrize(
    ("vendor", "nested", "enabled", "expected"),
    [
        ("AMD", "false", "0", "host-passthrough,disable=svm"),
        ("Intel", "false", "N", "host-passthrough,disable=vmx"),
        ("AMD", "true", "1", "host-passthrough,require=svm"),
        ("Intel", "true", "Y", "host-passthrough,require=vmx"),
        ("AMD", "true", "0", None),
        ("Intel", "true", "N", None),
        ("Other", "false", "1", None),
        ("AMD", "invalid", "1", None),
    ],
)
def test_explicit_cpu_policy(
    vendor: str, nested: str, enabled: str, expected: str | None
) -> None:
    tasks = yaml.safe_load((ROLE / "tasks/configure/00_validate.yml").read_text())
    task = next(t for t in tasks if t.get("register") == "libvirt_guest_cpu_policy")
    source = task["ansible.builtin.command"]["argv"][2]
    buffer = io.StringIO()
    xml = f"<capabilities><host><cpu><vendor>{vendor}</vendor></cpu></host></capabilities>"
    with (
        patch.object(sys, "argv", ["policy", nested, "qemu:///system"]),
        patch.object(subprocess, "check_output", return_value=xml),
        patch.object(Path, "is_file", return_value=True),
        patch.object(Path, "read_text", return_value=enabled),
        contextlib.redirect_stdout(buffer),
    ):
        if expected is None:
            with pytest.raises(SystemExit):
                exec(compile(source, "cpu-policy", "exec"), {})
        else:
            exec(compile(source, "cpu-policy", "exec"), {})
            assert buffer.getvalue().strip() == expected
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["libvirt_guest_nested_virtualization"] is False
    assert defaults["libvirt_guest_ubuntu_version"] == "24.04"
    argv = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())[-1][
        "ansible.builtin.command"
    ]["argv"]
    assert argv[argv.index("--cpu") + 1] == "{{ libvirt_guest_cpu_policy.stdout }}"


def test_prepared_disk_checks_precede_boot() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    names = [task["name"] for task in tasks]
    stat_idx = names.index(
        "Inspect the newly prepared guest disk without following symlinks"
    )
    identity_idx = names.index("Require an independent regular guest disk")
    image_idx = names.index("Inspect the prepared guest disk format and capacity")
    guard_idx = names.index(
        "Require a standalone guest disk with exact reviewed capacity"
    )
    render_idx = names.index("Render dedicated guest cloud initialization")
    assert stat_idx < identity_idx < image_idx < guard_idx < render_idx < len(tasks) - 1
    assert tasks[stat_idx]["ansible.builtin.stat"]["follow"] is False
    assert tasks[stat_idx]["ansible.builtin.stat"]["get_checksum"] is False
    assert tasks[image_idx]["ansible.builtin.command"]["argv"] == [
        "qemu-img",
        "info",
        "-f",
        "qcow2",
        "--output=json",
        "{{ libvirt_guest_disk }}",
    ]
    identity = tasks[identity_idx]["ansible.builtin.assert"]["that"]
    for condition in (
        "isreg",
        "islnk",
        "uid == 0",
        "nlink == 1",
        "inode",
        "wgrp",
        "woth",
    ):
        assert any(condition in check for check in identity)
    image = tasks[guard_idx]["ansible.builtin.assert"]["that"]
    for condition in (
        "qcow2",
        "backing-filename",
        "data-file",
        "encrypted",
        "virtual-size",
    ):
        assert any(condition in check for check in image)
    assert "when" not in tasks[identity_idx]
    assert "when" not in tasks[guard_idx]
