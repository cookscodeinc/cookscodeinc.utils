# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Test connected guest identity and transition ordering without running Libvirt."""

import runpy
from pathlib import Path

import pytest
import yaml

ROLE = Path(__file__).parents[1] / "roles/libvirt_guest"
VERIFY = runpy.run_path(str(ROLE / "files/connected_lifecycle_probe.py"))[
    "verify_domain"
]
NAME = "agent-proof"
UUID = "492801b9-3b9f-409e-8655-aa136b91e05e"
DISK = Path("/var/lib/libvirt/images") / NAME / "disk.qcow2"
XML = f"""
<domain type="kvm"><name>{NAME}</name><uuid>{UUID}</uuid><on_reboot>destroy</on_reboot>
<devices>
<interface type="network"><source network="{NAME}"/></interface>
<disk type="file" device="disk"><source file="{DISK}"/><backingStore/></disk>
<disk type="file" device="cdrom"/>
</devices>
</domain>
"""


def test_accepts_enrolled_disk_and_connected_domain():
    VERIFY(XML, (NAME, UUID, NAME, DISK))


@pytest.mark.parametrize(
    ("old", "new", "diagnostic"),
    [
        ('type="kvm"', 'type="qemu"', "identity"),
        ("destroy", "restart", "stop-on-reboot"),
        ("</devices>", "<hostdev/></devices>", "host attachment"),
        ('interface type="network"', 'interface type="bridge"', "interface"),
        (f'network="{NAME}"', 'network="agent-other"', "network"),
        (str(DISK), "/tmp/other.qcow2", "disk source changed"),
        ("<backingStore/>", '<backingStore type="file"/>', "backing"),
        (
            'device="cdrom"/>',
            'device="cdrom"><source file="/tmp/seed.iso"/></disk>',
            "media",
        ),
    ],
)
def test_rejects_changed_domain(old, new, diagnostic):
    with pytest.raises(ValueError, match=diagnostic):
        VERIFY(XML.replace(old, new), (NAME, UUID, NAME, DISK))


def test_connected_sequence_preserves_disconnected_boot_and_requires_lock():
    state = ROLE / "tasks/state"
    role = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert any(task.get("when") == 'libvirt_guest_state == "boot"' for task in role)
    tasks = yaml.safe_load((state / "connected.yml").read_text())
    assert "root-held lock" in tasks[1]["name"]
    operations = tasks[-1]["block"]
    operation_names = [task["name"] for task in operations]
    stop = operation_names.index(
        "Shut the exact guest down cleanly, with no forced stop"
    )
    assert operations[stop]["ansible.builtin.include_tasks"] == "shutdown.yml"
    shutdown = yaml.safe_load((state / "shutdown.yml").read_text())
    assert [task["name"] for task in shutdown] == [
        "Request a bounded graceful shutdown of the exact guest",
        "Wait for verified normal shutdown with no forced stop",
    ]
    assert (
        operation_names.index(
            "Require the enrolled socket and service to be stopped before shutdown"
        )
        < stop
    )
    start_group = operations[stop + 1]["block"]
    assert start_group[-2]["ansible.builtin.include_tasks"] == "connected_network.yml"
    assert "Start only the existing exact approved guest" == start_group[-1]["name"]
    assert "net-destroy" not in (state / "connected.yml").read_text()


def test_live_storage_index_is_metadata_only():
    live = XML.replace(f'file="{DISK}"', f'file="{DISK}" index="1"')
    VERIFY(live, (NAME, UUID, NAME, DISK), live=True)
    with pytest.raises(ValueError, match="source changed"):
        VERIFY(live, (NAME, UUID, NAME, DISK))
    with pytest.raises(ValueError, match="source changed"):
        VERIFY(
            live.replace('index="1"', 'index="x"'), (NAME, UUID, NAME, DISK), live=True
        )
    with pytest.raises(ValueError, match="source changed"):
        VERIFY(
            live.replace('index="1"', 'index="1" protocol="file"'),
            (NAME, UUID, NAME, DISK),
            live=True,
        )
    with pytest.raises(ValueError, match="backing"):
        VERIFY(
            live.replace("<backingStore/>", '<backingStore type="file"/>'),
            (NAME, UUID, NAME, DISK),
            live=True,
        )
