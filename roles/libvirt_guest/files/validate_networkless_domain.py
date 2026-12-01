# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Validate a proposed or inactive networkless Libvirt domain; read-only."""

import sys
import xml.etree.ElementTree as ET
from typing import NamedTuple
from uuid import UUID


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


class Definition(NamedTuple):
    name: str
    disk: str
    seed: str
    vcpus: int
    memory: int
    policy: str


def validate(xml: str, spec: Definition) -> str:
    name, disk, seed, vcpus, memory, policy = spec
    root = ET.fromstring(xml)
    require(
        root.tag == "domain" and root.get("type") == "kvm", "Unexpected domain type"
    )
    require(root.findtext("name") == name, "Unexpected domain name")
    identity = root.findtext("uuid", "")
    require(str(UUID(identity)) == identity, "Unexpected domain UUID")
    require(root.findtext("vcpu") == str(vcpus), "Unexpected CPU count")
    for key in ("memory", "currentMemory"):
        node = root.find(key)
        if node is None and key == "currentMemory":
            continue
        require(
            node is not None
            and node.get("unit", "KiB") == "KiB"
            and node.text == str(memory * 1024),
            "Unexpected memory",
        )
    cpu = root.find("cpu")
    require(
        policy in ("host-passthrough,disable=svm", "host-passthrough,disable=vmx")
        and cpu is not None
        and cpu.get("mode") == "host-passthrough"
        and cpu.find(f"./feature[@name='{policy.split('=')[1]}'][@policy='disable']")
        is not None,
        "Unexpected CPU virtualization policy",
    )
    os_config = root.find("os")
    require(os_config is not None, "Missing operating system configuration")
    require(
        os_config is not None
        and os_config.findtext("type") == "hvm"
        and all(
            os_config.find(tag) is None
            for tag in ("kernel", "initrd", "loader", "nvram", "cmdline")
        ),
        "Unexpected boot configuration",
    )
    require(
        all(not child.tag.startswith("{") for child in root),
        "Unexpected domain extension",
    )
    devices = root.find("devices")
    if devices is None:
        raise ValueError("Missing devices")
    allowed = {
        "emulator",
        "disk",
        "controller",
        "serial",
        "console",
        "input",
        "memballoon",
        "rng",
        "video",
        "audio",
    }
    unexpected = sorted({child.tag for child in devices if child.tag not in allowed})
    require(not unexpected, "Unexpected device: " + ", ".join(unexpected))
    audio = devices.findall("audio")
    require(
        len(audio) <= 1
        and all(
            item.attrib == {"id": "1", "type": "none"}
            and not len(item)
            and not (item.text or "").strip()
            for item in audio
        ),
        "Unexpected audio backend",
    )
    disks = devices.findall("disk")
    require(len(disks) == 2, "Unexpected disk count")
    expected = {"disk": (disk, "qcow2"), "cdrom": (seed, "raw")}
    for entry in disks:
        kind = entry.get("device", "")
        require(kind in expected, "Unexpected disk type")
        path, fmt = expected.pop(kind)
        source = entry.find("source")
        driver = entry.find("driver")
        require(
            entry.get("type") == "file"
            and source is not None
            and source.attrib == {"file": path}
            and len(source) == 0
            and driver is not None
            and driver.get("type") == fmt,
            "Unexpected disk source or format",
        )
        require(
            not any(item.attrib or len(item) for item in entry.findall("backingStore"))
            and all(
                entry.find(tag) is None for tag in ("dataStore", "auth", "encryption")
            ),
            "Unexpected backing storage",
        )
        require(
            (entry.find("readonly") is not None) == (kind == "cdrom"),
            "Unexpected disk access",
        )
        if kind == "disk":
            target = entry.find("target")
            require(
                target is not None and target.get("bus") == "virtio",
                "Unexpected system disk bus",
            )
    for entry in devices:
        if entry.tag == "disk":
            continue
        if entry.tag == "rng":
            backend = entry.find("backend")
            require(
                backend is not None
                and backend.get("model") == "random"
                and backend.text == "/dev/urandom",
                "Unexpected random source",
            )
        else:
            require(entry.find(".//source") is None, "Unexpected device source")
        if entry.tag in ("serial", "console"):
            require(entry.get("type") == "pty", "Unexpected console transport")
    require(not expected, "Missing reviewed disk")
    return identity


if __name__ == "__main__":
    try:
        name, disk, seed, cpus, memory, policy = sys.argv[1:]
        identity = validate(
            sys.stdin.read(),
            Definition(name, disk, seed, int(cpus), int(memory), policy),
        )
    except (ValueError, ET.ParseError) as exc:
        sys.exit(str(exc))
    print(identity)
