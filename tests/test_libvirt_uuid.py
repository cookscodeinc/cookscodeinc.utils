# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A new guest and network take the UUID the settings choose; without one, libvirt picks it."""

from pathlib import Path

import pytest
import yaml
from jinja2 import Environment

ROLES = Path(__file__).resolve().parents[1] / "roles"
UUID = "11111111-2222-4333-8444-555555555555"


def render(text, **values):
    env = Environment(trim_blocks=True)  # Ansible's own setting for templates
    return env.from_string(text).render(**values)


@pytest.mark.parametrize(("chosen", "count"), [("", 0), (UUID, 1)])
def test_network_uuid(chosen, count):
    text = (ROLES / "libvirt_network/templates/network.xml.j2").read_text()
    xml = render(
        text,
        libvirt_network_name="agent-example",
        libvirt_network_uuid=chosen,
        libvirt_network_bridge="virbr-example",
        libvirt_network_addresses={"host": "192.0.2.1", "prefix": 28},
    )
    assert xml.count("<uuid>") == count and xml.count(UUID) == count


@pytest.mark.parametrize("chosen", ["", UUID])
def test_guest_uuid(chosen):
    tasks = yaml.safe_load((ROLES / "libvirt_guest/tasks/state/install.yml").read_text())
    create = next(
        task["ansible.builtin.command"]["argv"]
        for task in tasks
        if task["name"].startswith("Create guest without host mounts")
    )
    argv = render(
        create,
        libvirt_guest_create_argv=["virt-install"],
        libvirt_guest_stop_on_reboot=False,
        libvirt_guest_uuid=chosen,
    )
    assert argv == str(["virt-install"] + (["--uuid", chosen] if chosen else []))
