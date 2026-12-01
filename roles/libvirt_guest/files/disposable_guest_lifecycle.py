# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Inspect or retire one stopped disposable guest on an exclusive isolated lab."""

import argparse
import json
import os
import re
import stat
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from uuid import UUID

ROOT = Path("/var/lib/libvirt/images")
FILES = {"disk.qcow2", "seed.iso", "domain.xml", "user-data.yml", "meta-data.yml"}
URI = "qemu:///system"


def require(ok: bool, message: str) -> None:
    if not ok:
        raise ValueError(message)


def canonical(value: str) -> bool:
    return str(UUID(value)) == value


def run(*args: str) -> str:
    return subprocess.check_output(
        args, text=True, timeout=60, env={**os.environ, "LC_ALL": "C"}
    ).strip()


def virsh(*args: str, write: bool = False) -> str:
    return run("virsh", *([] if write else ["-r"]), "-c", URI, *args)


def check_host(host: str) -> None:
    require(canonical(host), "Require explicit host UUID")
    require(
        Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower() == host,
        "Unexpected host identity",
    )
    require(run("systemd-detect-virt", "--vm") == "kvm", "Require isolated KVM lab")
    for family in ("-4", "-6"):
        routes = json.loads(run("ip", "-j", family, "route", "show", "table", "all"))
        require(
            not any(
                r.get("dst") in ("default", "0.0.0.0/0", "::/0")
                or "gateway" in r
                or "via" in r
                for r in routes
            ),
            "Unexpected route",
        )
    require(not virsh("net-list", "--name"), "Active internal network")


def check_xml(xml: str, name: str, identity: str, directory: Path) -> list[str]:
    require(
        len(xml) <= 262144 and "<!DOCTYPE" not in xml and "<!ENTITY" not in xml,
        "Unsafe XML",
    )
    root = ET.fromstring(xml)
    require(
        root.tag == "domain"
        and root.get("type") == "kvm"
        and root.findtext("name") == name
        and root.findtext("uuid") == identity,
        "Unexpected domain identity",
    )
    devices = root.find("devices")
    if devices is None:
        raise ValueError("Missing devices")
    expected = {"disk": directory / "disk.qcow2", "cdrom": directory / "seed.iso"}
    for disk in devices.findall("disk"):
        kind = disk.get("device", "")
        require(kind in expected, "Unexpected disk device")
        source = disk.find("source")
        require(
            disk.get("type") == "file"
            and source is not None
            and source.attrib == {"file": str(expected.pop(kind))}
            and not len(source),
            "Unexpected disk source",
        )
        require(
            not any(node.attrib or len(node) for node in disk.findall("backingStore"))
            and all(
                disk.find(tag) is None for tag in ("dataStore", "auth", "encryption")
            ),
            "Unexpected backing storage",
        )
    require(not expected, "Missing dedicated disk")
    # This is a retirement identity check, not permission to boot. Unknown
    # devices are reported, not adopted or accessed by the retirement action.
    return sorted(child.tag for child in devices)


def check_directory(directory: Path) -> set[str]:
    for path in (directory, *directory.parents):
        info = path.lstat()
        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0
            and not info.st_mode & 0o022,
            "Unsafe storage directory",
        )
    names = {p.name for p in directory.iterdir()}
    require(names == FILES, "Unexpected or incomplete fixture file set")
    identities = set()
    for name in names:
        info = (directory / name).lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == 0
            and info.st_nlink == 1
            and not info.st_mode & 0o022,
            "Unsafe fixture file",
        )
        key = (info.st_dev, info.st_ino)
        require(key not in identities, "Shared fixture file")
        identities.add(key)
    return names


def lifecycle(name: str, identity: str, host: str, teardown: bool) -> dict[str, object]:
    require(os.geteuid() == 0, "Require authorized privilege escalation")
    require(
        re.fullmatch(r"agent-[a-z0-9][a-z0-9-]{0,35}", name) is not None
        and canonical(identity)
        and identity != host,
        "Invalid fixture identity",
    )
    directory = ROOT / name
    check_host(host)
    domains = virsh("list", "--all", "--uuid").split()
    # Only one fixture in the lab is allowed; no unrelated disk references.
    require(domains in ([], [identity]), "Unexpected domains")
    if not domains and not directory.exists() and not directory.is_symlink():
        return {"status": "absent", "changed": False}
    names = check_directory(directory)
    stored = (directory / "domain.xml").read_text()
    check_xml(stored, name, identity, directory)
    devices: list[str] = []
    if domains:
        require(virsh("domstate", identity) == "shut off", "Fixture is not stopped")
        require(
            not virsh("list", "--all", "--autostart", "--uuid"), "Autostart enabled"
        )
        require(not virsh("snapshot-list", identity, "--name"), "Snapshots present")
        xml = virsh("dumpxml", "--inactive", identity)
        devices = check_xml(xml, name, identity, directory)
    report: dict[str, object] = {
        "status": "stopped" if domains else "unregistered",
        "uuid": identity,
        "devices": devices,
        "files": sorted(names),
        "changed": False,
        "boot_authorized": False,
    }
    if not teardown:
        return report
    # Exclusive lab only; no concurrent libvirt or filesystem management.
    check_host(host)
    require(virsh("list", "--all", "--uuid").split() == domains, "Domains changed")
    require(check_directory(directory) == names, "Storage changed")
    if domains:
        require(
            virsh("domstate", identity) == "shut off"
            and not virsh("list", "--all", "--autostart", "--uuid")
            and virsh("dumpxml", "--inactive", identity) == xml,
            "Definition changed",
        )
        # No --remove-all-storage, force, snapshot deletion or managed-save flags.
        virsh("undefine", identity, write=True)
    require(not virsh("list", "--all", "--uuid"), "Unexpected registered domain")
    require(check_directory(directory) == names, "Storage changed after undefine")
    for filename in sorted(names):
        (directory / filename).unlink()
    directory.rmdir()
    return {
        "status": "absent",
        "uuid": identity,
        "changed": True,
        "boot_authorized": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("uuid")
    parser.add_argument("host_uuid")
    parser.add_argument("--teardown", action="store_true")
    args = parser.parse_args()
    try:
        print(
            json.dumps(lifecycle(args.name, args.uuid, args.host_uuid, args.teardown))
        )
    except (ValueError, OSError, subprocess.SubprocessError, ET.ParseError) as exc:
        parser.exit(1, "Lifecycle stopped: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
