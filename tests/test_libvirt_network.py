# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check the temporary network and guest interface contract."""

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROLES = Path(__file__).resolve().parents[1] / "roles"
NETWORK = ROLES / "libvirt_network"
GUEST = ROLES / "libvirt_guest"


def test_network_creation_is_opt_in() -> None:
    defaults = yaml.safe_load((NETWORK / "defaults/main.yml").read_text())
    assert defaults["libvirt_network_create_approved"] is False
    main = yaml.safe_load((NETWORK / "tasks/main.yml").read_text())
    assert main[1]["when"] == [
        "libvirt_network_create_approved | bool",
        "not ansible_check_mode",
    ]


def test_temporary_network_and_guard_order() -> None:
    tasks = yaml.safe_load((NETWORK / "tasks/state/install.yml").read_text())[1]
    actions = [
        a["ansible.builtin.command"]["argv"]
        for a in tasks["block"]
        if "ansible.builtin.command" in a
    ]
    assert actions[0][:2] == ["nft", "--check"]
    assert actions[1][:2] == ["nft", "--file"]
    assert actions[2][3] == "net-create"
    assert not any("net-define" in argv or "net-autostart" in argv for argv in actions)


def test_network_templates_do_not_enable_egress() -> None:
    env = Environment(undefined=StrictUndefined, autoescape=False)
    values = {
        "libvirt_network_name": "agent-fixture",
        "libvirt_network_bridge": "virbr-agent",
        "libvirt_network_guard_table": "cookscodeinc_agent_guard",
        "libvirt_network_addresses": {
            "host": "192.168.253.1",
            "guest": "192.168.253.2",
            "prefix": 28,
        },
    }
    xml = ET.fromstring(
        env.from_string((NETWORK / "templates/network.xml.j2").read_text()).render(
            values
        )
    )
    assert xml.find("forward") is None
    assert xml.find("ip/dhcp") is None
    dns = xml.find("dns")
    assert dns is not None and dns.get("enable") == "no"
    guard = env.from_string((NETWORK / "templates/guard.nft.j2").read_text()).render(
        values
    )
    assert "flush" not in guard
    assert 'forward iifname "virbr-agent" drop' in guard
    assert 'forward oifname "virbr-agent" drop' in guard
    assert 'input iifname "virbr-agent" drop' in guard
    assert 'output oifname "virbr-agent" drop' in guard
    assert "tcp sport 22 ct state established ct direction reply accept" in guard
    assert (
        "tcp dport 22 ct state { new, established } ct direction original accept"
        in guard
    )


def test_guest_static_network_has_no_routes_or_dns() -> None:
    env = Environment(undefined=StrictUndefined, autoescape=False)
    config = yaml.safe_load(
        env.from_string((GUEST / "templates/network-config.yml.j2").read_text()).render(
            libvirt_network_verified={
                "mac": "52:54:00:ac:00:02",
                "addresses": {"guest": "192.168.253.2", "prefix": 28},
            }
        )
    )
    interface = config["ethernets"]["fixture"]
    assert interface["dhcp4"] is False
    assert interface["dhcp6"] is False
    assert interface["accept-ra"] is False
    assert interface["link-local"] == []
    assert interface["addresses"] == ["192.168.253.2/28"]
    assert not {"routes", "gateway4", "nameservers"} & interface.keys()


@pytest.mark.parametrize(
    ("version", "output", "expected"),
    [
        ("24.04", "ubuntu-lts-latest, ubuntu24.04, ubuntunoble\n", True),
        ("24.04", "ubuntu24.04\n", True),
        ("24.04", "ubuntu24.04-extra, ubuntu24.040", False),
        ("24.04", "ubuntu22.04", False),
        ("22.04", "ubuntu22.04, ubuntujammy", True),
        ("22.04", "ubuntu22.040", False),
    ],
)
def test_actual_os_alias_condition(version: str, output: str, expected: bool) -> None:
    tasks = yaml.safe_load((GUEST / "tasks/configure/00_validate.yml").read_text())
    task = next(
        a
        for a in tasks
        if a["name"]
        == "Require the reviewed cloud initialization and operating system options"
    )
    expr = task["ansible.builtin.assert"]["that"][1]
    env = Environment(undefined=StrictUndefined, autoescape=False)
    assert (
        env.compile_expression(expr)(
            libvirt_guest_osinfo={"stdout": output},
            libvirt_guest_ubuntu_version=version,
        )
        is expected
    )


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("clear", True),
        ("route", False),
        ("address", False),
        ("bridge", False),
        ("reserved-network", False),
        ("reserved-bridge", False),
        ("reserved-subnet", False),
        ("guest-network", False),
        ("guest-mac", False),
        ("guard", False),
        ("public", False),
    ],
)
def test_actual_collision_preflight(
    scenario: str, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Execute the actual read-only preflight against synthetic command output."""
    tasks = yaml.safe_load((NETWORK / "tasks/configure/00_validate.yml").read_text())
    source = tasks[1]["ansible.builtin.command"]["argv"][2]
    subnet = "8.8.8.0/28" if scenario == "public" else "192.168.253.0/28"

    name = "agent-sandbox" if scenario == "reserved-network" else "default"
    bridge = "virbr-agent" if scenario == "reserved-bridge" else "virbr0"
    ip = "192.168.253.1" if scenario == "reserved-subnet" else "192.168.122.1"
    network = "agent-sandbox" if scenario == "guest-network" else "default"
    mac = "52:54:00:ac:00:02" if scenario == "guest-mac" else "52:54:00:00:00:01"
    virsh = ("virsh", "-c", "qemu:///system")
    responses = {
        ("ip", "-j", "link", "show"): json.dumps(
            [{"ifname": "virbr-agent"}] if scenario == "bridge" else []
        ),
        ("ip", "-j", "-4", "route", "show", "table", "all"): json.dumps(
            [{"dst": "192.168.0.0/16"}] if scenario == "route" else []
        ),
        ("ip", "-j", "-4", "address", "show"): json.dumps(
            [
                {
                    "ifname": "eth0",
                    "addr_info": [
                        {"family": "inet", "local": "192.168.253.1", "prefixlen": 24}
                    ],
                }
            ]
            if scenario == "address"
            else []
        ),
        (*virsh, "net-list", "--all", "--name"): name + "\n",
        (*virsh, "net-dumpxml", name): (
            f'<network><name>{name}</name><bridge name="{bridge}"/>'
            f'<ip address="{ip}" prefix="24"/></network>'
        ),
        (*virsh, "list", "--all", "--name"): (
            "fixture\n" if scenario.startswith("guest-") else ""
        ),
        (*virsh, "dumpxml", "fixture"): (
            f'<domain><devices><interface><source network="{network}"/>'
            f'<mac address="{mac}"/></interface></devices></domain>'
        ),
        ("nft", "-j", "list", "tables"): json.dumps(
            {
                "nftables": (
                    [{"table": {"name": "cookscodeinc_agent_guard"}}]
                    if scenario == "guard"
                    else []
                )
            }
        ),
    }

    def fixture(args: tuple[str, ...], **kwargs: object) -> str:
        assert kwargs.get("text") is True
        return responses[args]

    monkeypatch.setattr(subprocess, "check_output", fixture)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "fixture",
            "agent-sandbox",
            "virbr-agent",
            subnet,
            "52:54:00:ac:00:02",
            "cookscodeinc_agent_guard",
        ],
    )
    if expected:
        exec(compile(source, "network-fixture", "exec"), {})
    else:
        with pytest.raises(SystemExit):
            exec(compile(source, "network-fixture", "exec"), {})
