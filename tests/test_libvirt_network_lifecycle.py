# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise lifecycle inspection without touching the host hypervisor or firewall."""

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

ROLE = Path(__file__).resolve().parents[1] / "roles/libvirt_network"
SPEC = importlib.util.spec_from_file_location(
    "lifecycle_probe", ROLE / "files/lifecycle_probe.py"
)
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)

NAME = "agent-example"
BRIDGE = "virbr-test"
NET = "10.198.124.32/28"
HOST_ADDRESS = "10.198.124.33"
MAC = "52:54:00:11:22:33"
NET_ID = "26e1c650-8624-4af4-8b02-4374ceb466e7"
HOST_ID = "161f79c4-5fa9-4199-b654-0a7d7c5d8169"
GUEST_ID = "492801b9-3b9f-409e-8655-aa136b91e05e"
TABLE = "cookscodeinc_agent_guard_virbr_test"


def fixture(monkeypatch, scenario):
    present = scenario != "absent"
    active = scenario in {"running", "running_no_guard", "running_ipv6", "foreign_port"}
    has_guard = scenario not in {"absent", "missing_guard", "running_no_guard"}
    ipv6_off = scenario not in {"bridge_ipv6", "running_ipv6"}
    persistent = scenario == "persistent"
    network = (
        f"<network><name>{NAME}</name><uuid>{NET_ID}</uuid>"
        f'<bridge name="{BRIDGE}" stp="off" delay="0"/>'
        f'<dns enable="no"/><ip address="{HOST_ADDRESS}" netmask="255.255.255.240"/>'
        "</network>"
    )
    if active:
        network = network.replace("<network>", "<network connections='1'>")
    if scenario == "foreign_attribute":
        network = network.replace("<network>", "<network trustGuestRxFilters='yes'>")
    if scenario == "second_connection":
        network = network.replace("<network>", "<network connections='2'>")
    if scenario == "forward":
        network = network.replace("<dns", '<forward mode="nat"/><dns')
    if scenario == "unexpected_route":
        network = network.replace("</network>", '<route address="10.0.0.0"/></network>')
    if scenario == "dns":
        network = network.replace('enable="no"', 'enable="yes"')
    if scenario == "wrong_uuid":
        network = network.replace(NET_ID, GUEST_ID)
    if scenario == "prefix":
        network = network.replace('netmask="255.255.255.240"', 'prefix="28"')
    guest = (
        f"<domain><uuid>{GUEST_ID}</uuid><devices>"
        f'<interface type="network"><mac address="{MAC}"/>'
        f'<source network="{NAME}"/><target dev="vnet0"/>'
        "</interface></devices></domain>"
    )
    saved = (
        guest if scenario != "inactive_drift" else guest.replace(NAME, "agent-other")
    )
    ports = ["vnet0"] if active else []
    if scenario in {"foreign_port", "stopped_port"}:
        ports.append("vnet9")
    addr = "10.198.124.35" if scenario == "bridge_address" else HOST_ADDRESS
    values = {
        ("virsh", "-c", "qemu:///system", "capabilities"): "<capabilities><host><uuid>"
        + (GUEST_ID if scenario == "wrong_host" else HOST_ID)
        + "</uuid></host></capabilities>",
        ("virsh", "-c", "qemu:///system", "net-list", "--name"): (
            NAME if present else ""
        ),
        ("virsh", "-c", "qemu:///system", "net-list", "--all", "--name"): (
            NAME if present else ""
        ),
        (
            "virsh",
            "-c",
            "qemu:///system",
            "net-list",
            "--all",
            "--persistent",
            "--name",
        ): (NAME if persistent else ""),
        ("virsh", "-c", "qemu:///system", "net-dumpxml", NAME): network,
        ("virsh", "-c", "qemu:///system", "list", "--all", "--name"): NAME,
        (
            "virsh",
            "-c",
            "qemu:///system",
            "list",
            "--all",
            "--persistent",
            "--name",
        ): NAME,
        ("virsh", "-c", "qemu:///system", "list", "--all", "--autostart", "--name"): (
            NAME if scenario == "autostart" else ""
        ),
        ("virsh", "-c", "qemu:///system", "dumpxml", NAME): guest,
        ("virsh", "-c", "qemu:///system", "dumpxml", NAME, "--inactive"): saved,
        ("virsh", "-c", "qemu:///system", "domstate", NAME): (
            "running" if active else "shut off"
        ),
        ("ip", "-j", "-d", "link", "show"): (
            [{"ifname": BRIDGE, "linkinfo": {"info_kind": "bridge"}}] if present else []
        ),
        ("ip", "-j", "link", "show", "master", BRIDGE): [
            {"ifname": port} for port in ports
        ],
        ("ip", "-j", "-4", "address", "show"): (
            [{"ifname": BRIDGE, "addr_info": [{"local": addr, "prefixlen": 28}]}]
            if present
            else []
        ),
        ("ip", "-j", "-6", "address", "show", "dev", BRIDGE): [
            {"ifname": BRIDGE, "addr_info": [] if ipv6_off else [{"local": "fe80::1"}]}
        ],
        ("sysctl", "-n", f"net.ipv6.conf.{BRIDGE}.disable_ipv6"): (
            "1" if ipv6_off else "0"
        ),
        ("ip", "-j", "-4", "route", "show", "table", "all"): (
            [{"dev": "dummy0", "dst": NET}] if scenario == "route_collision" else []
        ),
        ("nft", "-j", "list", "tables"): {
            "nftables": (
                [
                    {
                        "table": {
                            "name": TABLE,
                            "family": "ip" if scenario == "guard_family" else "inet",
                        }
                    }
                ]
                if has_guard
                else []
            )
        },
    }

    def read_only(*args):
        value = values[args]
        return value if isinstance(value, str) else json.dumps(value)

    monkeypatch.setattr(PROBE, "run", read_only)


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("absent", (False, False, False, False)),
        ("prefix", (True, False, True, True)),
        ("running", (True, True, True, True)),
        ("missing_guard", (True, False, False, True)),
        ("bridge_ipv6", (True, False, True, False)),
    ],
)
def test_probe_distinguishes_stopped_repair_from_safe_running(
    monkeypatch, scenario, expected
):
    fixture(monkeypatch, scenario)
    result = PROBE.probe([NAME, BRIDGE, NET, MAC, NET_ID, HOST_ID, GUEST_ID, TABLE])
    assert (
        tuple(result[key] for key in ("present", "running", "guard", "ipv6_disabled"))
        == expected
    )
    assert result["addresses"]["host"] == HOST_ADDRESS


@pytest.mark.parametrize(
    ("scenario", "error"),
    [
        ("persistent", "not transient"),
        ("foreign_attribute", "Unexpected network attributes"),
        ("second_connection", "Unexpected network attributes"),
        ("forward", "forwarding policy"),
        ("unexpected_route", "forwarding policy"),
        ("wrong_uuid", "Network identity"),
        ("wrong_host", "Host UUID"),
        ("dns", "Unexpected DNS"),
        ("inactive_drift", "Unexpected guest attachment or MAC"),
        ("autostart", "autostart"),
        ("bridge_address", "bridge addresses"),
        ("stopped_port", "attached port"),
        ("foreign_port", "active bridge ports"),
        ("route_collision", "route collision"),
        ("guard_family", "Guard identity"),
        ("running_no_guard", "Running guest lacks containment"),
        ("running_ipv6", "Running guest lacks containment"),
    ],
)
def test_probe_rejects_identity_and_isolation_drift(monkeypatch, scenario, error):
    fixture(monkeypatch, scenario)
    with pytest.raises(ValueError, match=error):
        PROBE.probe([NAME, BRIDGE, NET, MAC, NET_ID, HOST_ID, GUEST_ID, TABLE])


def test_candidate_mutation_requires_real_host_transaction():
    state = ROLE / "tasks/state"
    lifecycle = yaml.safe_load((state / "lifecycle.yml").read_text())
    gate = next(
        task
        for task in lifecycle
        if task["name"] == "Verify this host transaction holds the lifecycle lock"
    )
    probe = next(
        task
        for task in lifecycle
        if task.get("ansible.builtin.include_tasks") == "probe.yml"
    )
    restore = next(
        task
        for task in lifecycle
        if task.get("ansible.builtin.include_tasks") == "restore.yml"
    )
    readback = next(
        task
        for task in lifecycle
        if task["name"] == "Read back fixture identity and exact containment"
    )
    assert gate["become"] is True
    # The program, and the number of a run that took the lock itself.
    program, run = gate["ansible.builtin.command"]["argv"][-2:]
    assert "lifecycle_lock.py" in program and "libvirt_network_lock_run" in run
    assert (
        lifecycle.index(gate)
        < lifecycle.index(probe)
        < lifecycle.index(restore)
        < lifecycle.index(readback)
    )
    task_list = yaml.safe_load((state / "restore.yml").read_text())[1]["block"]
    order = {task["name"]: i for i, task in enumerate(task_list)}
    assert (
        order["Verify exact guard before restoring network"]
        < order["Restore transient network"]
    )
