# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Inspect the enrolled connected guest and its existing disk, without mutation."""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(*args):
    return subprocess.check_output(
        args, text=True, timeout=30, env={**os.environ, "LC_ALL": "C"}
    ).strip()


def virsh(*args):
    return read("virsh", "-r", "-c", "qemu:///system", *args)


def verify_domain(xml, expected, *, live=False):
    name, identity, network, disk = expected
    require("<!DOCTYPE" not in xml and len(xml) <= 262144, "Unsafe domain XML")
    root = ET.fromstring(xml)
    require(
        root.tag == "domain"
        and root.get("type") == "kvm"
        and root.findtext("name") == name
        and root.findtext("uuid") == identity,
        "Wrong enrolled guest identity",
    )
    require(root.findtext("on_reboot") == "destroy", "Expected stop-on-reboot policy")
    require(
        not any(
            node.tag.startswith("{http://libvirt.org/schemas/domain/qemu/")
            for node in root.iter()
        ),
        "Unexpected custom QEMU configuration",
    )
    devices = root.find("devices")
    require(
        devices is not None
        and not any(
            devices.findall(tag)
            for tag in ("filesystem", "hostdev", "redirdev", "shmem")
        ),
        "Unexpected host attachment",
    )
    interfaces = devices.findall("interface")
    require(
        len(interfaces) == 1 and interfaces[0].get("type") == "network",
        "Wrong interface",
    )
    source = interfaces[0].find("source")
    require(
        source is not None
        and source.get("network") == network
        and not set(source.attrib) - {"network", "bridge", "portid"},
        "Wrong guest network",
    )
    media = devices.findall("disk")
    require(
        all(
            item.get("device") == "disk"
            or (item.get("device") == "cdrom" and empty_drive(item, live=live))
            for item in media
        ),
        "Unexpected guest media",
    )
    disks = [item for item in media if item.get("device") == "disk"]
    require(len(disks) == 1, "Expected one enrolled guest disk")
    verify_disk_source(disks[0], disk, live=live)


def empty_drive(drive_xml, *, live):
    """A CD drive that holds no medium.

    A saved definition names no source for it. After a medium is taken out of a running guest
    (the first boot's cloud-init medium, entry point first_boot_media), libvirt's live output
    keeps an empty <source index='N'/>: the drive's place in the storage-chain enumeration. It
    names no medium, so it is accepted in live output only: one such element, with that one
    attribute and nothing inside it, on a drive without a backing chain or a copy job.
    """
    sources = drive_xml.findall("source")
    if not sources:
        return True
    return (
        live
        and len(sources) == 1
        and set(sources[0].attrib) == {"index"}
        and re.fullmatch(r"[1-9][0-9]{0,9}", sources[0].get("index", "")) is not None
        and len(sources[0]) == 0
        and not any(node.attrib or len(node) for node in drive_xml.findall(".//backingStore"))
        and drive_xml.find("mirror") is None
    )


def verify_disk_source(disk_xml, expected_disk, *, live):
    source = disk_xml.find("source")
    require(
        disk_xml.get("type") == "file"
        and source is not None
        and len(disk_xml.findall("source")) == 1,
        "Expected one file-backed guest disk source",
    )
    # Libvirt adds a storage-chain enumeration index to live output.
    # It never authorizes a different path or a backing store.
    allowed = {"file", "index"} if live else {"file"}
    require(
        source.get("file") == str(expected_disk)
        and not set(source.attrib) - allowed
        and (
            "index" not in source.attrib
            or re.fullmatch(r"[1-9][0-9]{0,9}", source.get("index", ""))
        )
        and len(source) == 0,
        "Guest disk source changed; source attributes: "
        + ", ".join(sorted(source.attrib))
        + "; child tags: "
        + ", ".join(sorted(node.tag for node in source)),
    )
    require(
        not any(
            node.attrib or len(node) for node in disk_xml.findall(".//backingStore")
        )
        and all(
            disk_xml.find(tag) is None
            for tag in ("dataStore", "auth", "encryption", "mirror")
        ),
        "Unexpected backing or mirrored guest storage",
    )


def inspect_disk(path, size):
    require(
        path.resolve(strict=True) == path, "Guest disk path contains a symbolic link"
    )
    metadata = path.lstat()
    require(
        stat.S_ISREG(metadata.st_mode) and metadata.st_nlink == 1,
        "Guest disk is not an enrolled regular file",
    )
    details = json.loads(
        read(
            "qemu-img",
            "info",
            "--force-share",
            "-f",
            "qcow2",
            "--output=json",
            str(path),
        )
    )
    require(
        details.get("format") == "qcow2"
        and details.get("virtual-size") == size * 1073741824
        and not details.get("encrypted", False)
        and not {"backing-filename", "full-backing-filename", "data-file"}
        & details.keys()
        and "data-file" not in details.get("format-specific", {}).get("data", {}),
        "Guest disk format, size, or backing storage changed",
    )
    return [metadata.st_dev, metadata.st_ino]


def inspect(argv):
    name, identity, host_uuid, network, size = argv[:5]
    name_prefix, network_prefix = argv[5:] or ("vm-", "vm-")
    require(
        all(str(uuid.UUID(value)) == value for value in (identity, host_uuid)),
        "Noncanonical UUID",
    )
    require(
        all(
            re.fullmatch(re.escape(prefix) + r"[a-z0-9][a-z0-9-]{0,35}", value)
            for prefix, value in ((name_prefix, name), (network_prefix, network))
        )
        and 16 <= int(size) <= 128,
        "Invalid connected guest scope",
    )
    require(
        ET.fromstring(virsh("capabilities")).findtext("host/uuid") == host_uuid,
        "Wrong Libvirt host",
    )
    info = virsh("dominfo", identity)
    for key in ("Persistent", "Managed save", "Autostart"):
        value = (
            r"(?:disable|no)"
            if key == "Autostart"
            else ("yes" if key == "Persistent" else "no")
        )
        require(
            re.search(rf"^{key}:[ \t]+{value}$", info, re.M) is not None, f"Wrong {key}"
        )
    disk = Path("/var/lib/libvirt/images") / name / "disk.qcow2"
    before = virsh("dumpxml", "--inactive", identity)
    verify_domain(before, (name, identity, network, disk))
    state = virsh("domstate", identity)
    require(state in {"running", "shut off"}, "Unexpected guest state")
    if state == "running":
        verify_domain(
            virsh("dumpxml", identity), (name, identity, network, disk), live=True
        )
    disk_id = inspect_disk(disk, int(size))
    return {
        "disk_id": disk_id,
        "definition_sha256": hashlib.sha256(before.encode()).hexdigest(),
        "state": state,
    }


if __name__ == "__main__":
    try:
        print(json.dumps(inspect(sys.argv[1:])))
    except (
        KeyError,
        ValueError,
        OSError,
        ET.ParseError,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(f"Connected lifecycle refused: {error}")
