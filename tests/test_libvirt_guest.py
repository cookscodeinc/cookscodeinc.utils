# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Protect the guest creation boundary and fixture identity."""

import json
from pathlib import Path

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
