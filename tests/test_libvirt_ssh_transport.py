# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Validate the supported transport renders and destructive state boundaries."""

import hashlib
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROLE = Path(__file__).parents[1] / "roles/libvirt_ssh_transport"
VALUES = {
    "libvirt_ssh_transport_guest_address": "192.0.2.34",
    "libvirt_ssh_transport_socket_path": "/home/test-controller/.agent-example.sock",
    "libvirt_ssh_transport_controller_user": "test-controller",
    "libvirt_ssh_transport_name": "agent-example-ssh",
}


@pytest.mark.parametrize(
    ("unit", "expected"),
    [
        ("socket", "2e8cff31b26f6f4fa11e836c531f36b5f0b2826335f983f07d181cf5fcef6e02"),
        ("service", "600c723847faf7a4c8268ac15e28ca509a62fa73f690e47606ab6b5667e0931f"),
    ],
)
def test_units_match_reviewed_synthetic_bytes(unit, expected):
    environment = Environment(undefined=StrictUndefined, keep_trailing_newline=True)
    path = ROLE / "templates" / f"transport.{unit}.j2"
    rendered = environment.from_string(path.read_text()).render(VALUES)
    assert hashlib.sha256(rendered.encode()).hexdigest() == expected


def test_transport_install_and_retirement_are_independently_approved():
    root = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    checks = root[0]["ansible.builtin.assert"]["that"]
    assert any(
        '!= "present"' in rule and "configuration_approved" in rule for rule in checks
    )
    assert any(
        '!= "teardown"' in rule and "teardown_approved" in rule for rule in checks
    )
    p = yaml.safe_load((ROLE / "tasks/present.yml").read_text())
    copy = next(
        task
        for task in p[2]["block"]
        if "force" in task.get("ansible.builtin.template", {})
    )
    assert copy["ansible.builtin.template"]["force"] is False
    assert "enabled:" not in (ROLE / "tasks/present.yml").read_text()


def test_transport_cannot_change_host_ssh_or_guest_storage():
    files = ["present.yml", "recover.yml", "stop.yml", "teardown.yml"]
    content = "\n".join((ROLE / "tasks" / name).read_text() for name in files)
    assert "/etc/ssh" not in content
    assert "/var/lib/libvirt" not in content
    assert "ip route" not in content
