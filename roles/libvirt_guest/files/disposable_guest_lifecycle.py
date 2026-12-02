# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Inspect, retire or boot-test one disposable guest on an exclusive isolated lab."""

import argparse
import errno
import hashlib
import json
import os
import pty
import re
import select
import stat
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import NamedTuple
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


def verify_boot_devices(xml: str) -> None:
    """Additional pre-start restrictions beyond the retirement identity check."""
    root = ET.fromstring(xml)
    os_config = root.find("os")
    require(os_config is not None, "Missing boot configuration")
    require(
        os_config is not None
        and all(
            node.tag in ("type", "boot", "bootmenu", "bios", "smbios")
            for node in os_config
        )
        and [node.get("dev") for node in os_config.findall("boot")] == ["hd"],
        "Unexpected boot path",
    )
    for child in root:
        if child.tag == "metadata":
            require(
                all(
                    node.tag
                    == "{http://libosinfo.org/xmlns/libvirt/domain/1.0}libosinfo"
                    for node in child
                ),
                "Unexpected metadata namespace",
            )
            continue
        require(
            all(
                not node.tag.startswith("{")
                and all(not key.startswith("{") for key in node.attrib)
                for node in child.iter()
            ),
            "Unexpected domain extension",
        )
    for tag in (
        "memoryBacking",
        "numatune",
        "idmap",
        "launchSecurity",
        "sysinfo",
        "keywrap",
    ):
        require(root.find(tag) is None, "Unexpected host resource configuration")
    devices = root.find("devices")
    if devices is None:
        raise ValueError("Missing devices")
    require(
        devices.findtext("emulator") == "/usr/bin/qemu-system-x86_64",
        "Unexpected emulator",
    )
    require(
        all(
            node.tag
            in {
                "emulator",
                "disk",
                "controller",
                "serial",
                "console",
                "input",
                "memballoon",
                "rng",
                "audio",
            }
            for node in devices
        ),
        "Unexpected boot device",
    )
    require(
        len(devices.findall("console")) == 1 and len(devices.findall("serial")) <= 1,
        "Unexpected console count",
    )
    for port in (*devices.findall("serial"), *devices.findall("console")):
        require(
            port.attrib == {"type": "pty"}
            and all(node.tag in ("target", "alias", "address") for node in port),
            "Unexpected console transport",
        )
        target = port.find("target")
        require(
            target is None
            or (
                target.get("port", "0") == "0"
                and target.get("type", "serial") in ("serial", "isa-serial")
            ),
            "Unexpected console target",
        )
    require(
        all(
            node.get("type") in ("pci", "usb", "sata", "virtio-serial")
            for node in devices.findall("controller")
        ),
        "Unexpected controller",
    )
    require(
        all(
            node.get("type") in ("mouse", "keyboard", "tablet")
            and node.get("bus") in ("ps2", "usb", "virtio")
            for node in devices.findall("input")
        ),
        "Unexpected input device",
    )


def boot_preflight(
    name: str, identity: str, host: str, reviewed: str, size: int
) -> None:
    require(
        lifecycle(name, identity, host, False)["status"] == "stopped",
        "Require an existing stopped fixture",
    )
    xml = virsh("dumpxml", "--inactive", identity)
    require(
        hashlib.sha256(xml.encode()).hexdigest() == reviewed,
        "Reviewed definition changed",
    )
    verify_boot_devices(xml)
    info = virsh("dominfo", identity)
    require(
        re.search(r"^Managed save:\s+no$", info, re.MULTILINE) is not None,
        "Managed save state is not explicitly absent",
    )
    disk = ROOT / name / "disk.qcow2"
    data = json.loads(
        run("qemu-img", "info", "-f", "qcow2", "--output=json", str(disk))
    )
    require(
        data.get("format") == "qcow2"
        and data.get("virtual-size") == size * 1073741824
        and not data.get("encrypted", False)
        and not any(
            key in data
            for key in ("backing-filename", "full-backing-filename", "data-file")
        )
        and "data-file" not in data.get("format-specific", {}).get("data", {}),
        "Unexpected guest disk format or backing storage",
    )


def verify_probe_seed(path: Path, nonce: str) -> None:
    with path.open("rb") as stream:
        data = stream.read(65537)
    require(len(data) <= 65536, "Unexpected seed source size")
    markers = re.findall(rb"(?m)^# cookscodeinc-worker-probe: ([0-9a-f]{64})$", data)
    require(
        markers == ([nonce.encode("ascii")] if nonce else []),
        "Prepared worker probe identity does not match approval",
    )
    require(
        (b"cookscodeinc-worker-probe.py" in data) == bool(nonce),
        "Unexpected worker seed content",
    )


class ConsoleObservation(NamedTuple):
    cloud_init_finished: bool
    serial_login_seen: bool
    probe_seen: bool

    @property
    def ready(self) -> bool:
        return all(self)

    def summary(self) -> str:
        return (
            f"cloud_init_finished={self.cloud_init_finished}, "
            f"serial_login_seen={self.serial_login_seen}, "
            f"probe_seen={self.probe_seen}"
        )


class ConsoleEvidence:
    """Keep a bounded rolling buffer; never emit raw console text or send input."""

    def __init__(self, name: str, nonce: str = "") -> None:
        self.name = name
        require(
            nonce == "" or re.fullmatch(r"[0-9a-f]{64}", nonce) is not None,
            "Invalid worker probe identity",
        )
        self.expected_probe = (
            (
                "COOKSCODEINC_WORKER_PROBE_V1 "
                + nonce
                + " "
                + hashlib.sha256(
                    ("offline-worker-v1:" + nonce).encode("ascii")
                ).hexdigest()
            ).encode("ascii")
            if nonce
            else b""
        )
        self.probe_seen = not nonce
        self.buffer = b""
        self.cloud_init = False
        self.login = False

    def feed(self, data: bytes) -> None:
        self.buffer = (self.buffer + data)[-65536:]
        normalized = self.buffer.replace(b"\r", b"")
        if self.expected_probe:
            self.probe_seen = (
                self.probe_seen
                or re.search(
                    rb"(?:^|\n)" + re.escape(self.expected_probe) + rb"\n", normalized
                )
                is not None
            )
        self.cloud_init = (
            self.cloud_init
            or re.search(
                rb"Cloud-init v\. [^\n]{1,200} finished at [^\n]{1,300}DataSourceNoCloud",
                normalized,
            )
            is not None
        )
        self.login = (
            self.login
            or re.search(
                rb"(?:^|\n)" + re.escape(self.name.encode()) + rb" login:", normalized
            )
            is not None
        )

    @property
    def ready(self) -> bool:
        return self.cloud_init and self.login and self.probe_seen


def observe_console(
    identity: str, name: str, timeout: int, nonce: str = ""
) -> ConsoleObservation:
    master, slave = pty.openpty()
    child = None
    evidence = ConsoleEvidence(name, nonce)
    try:
        child = subprocess.Popen(
            ["virsh", "-c", URI, "start", identity, "--console"],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
            env={**os.environ, "LC_ALL": "C"},
        )
        os.close(slave)
        slave = -1
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not evidence.ready:
            remaining = deadline - time.monotonic()
            if select.select([master], [], [], min(1.0, max(0.0, remaining)))[0]:
                try:
                    data = os.read(master, 8192)
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
                    break
                if not data:
                    break
                evidence.feed(data)
            elif child.poll() is not None:
                break
        return ConsoleObservation(
            evidence.cloud_init, evidence.login, evidence.probe_seen
        )
    finally:
        if slave >= 0:
            os.close(slave)
        os.close(master)
        if child is not None:
            # Terminate only the local virsh console process, not the domain.
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)


def stop_after_boot(identity: str, timeout: int) -> None:
    if virsh("domstate", identity) == "shut off":
        return
    virsh("shutdown", identity, "--mode", "acpi", write=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if virsh("domstate", identity) == "shut off":
            return
        time.sleep(1)
    raise ValueError(
        "Graceful shutdown timed out; fixture may still be running; no forced stop"
    )


class SeedIdentity(NamedTuple):
    device: int
    inode: int
    mode: int
    digest: str


def seed_identity(fd: int) -> SeedIdentity:
    info = os.fstat(fd)
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and stat.S_IMODE(info.st_mode) in (0o600, 0o644)
        and 0 < info.st_size <= 16777216,
        "Unsafe fixture seed",
    )
    os.lseek(fd, 0, os.SEEK_SET)
    content = hashlib.sha256()
    remaining = info.st_size
    while remaining:
        block = os.read(fd, min(1048576, remaining))
        require(bool(block), "Incomplete fixture seed")
        content.update(block)
        remaining -= len(block)
    require(not os.read(fd, 1), "Fixture seed grew during inspection")
    after = os.fstat(fd)
    require(
        (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
            info.st_mode,
            info.st_uid,
            info.st_gid,
            info.st_nlink,
        )
        == (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
            after.st_mode,
            after.st_uid,
            after.st_gid,
            after.st_nlink,
        ),
        "Fixture seed changed during inspection",
    )
    return SeedIdentity(
        info.st_dev, info.st_ino, stat.S_IMODE(info.st_mode), content.hexdigest()
    )


def restore_stopped_seed(directory: Path, fd: int, before: SeedIdentity) -> bool:
    # Only the same read-only seed captured before this approved boot may
    # be restored. Never adopt an existing foreign file or follow a link.
    for path in (directory, *directory.parents):
        info = path.lstat()
        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0
            and not info.st_mode & 0o022,
            "Unsafe storage directory",
        )
    require(
        {p.name for p in directory.iterdir()} == FILES,
        "Unexpected or incomplete fixture file set",
    )
    identities = set()
    for name in FILES:
        info = (directory / name).lstat()
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and not info.st_mode & 0o022,
            "Unsafe fixture file",
        )
        key = (info.st_dev, info.st_ino)
        require(key not in identities, "Shared fixture file")
        identities.add(key)
        if name == "seed.iso":
            require(key == (before.device, before.inode), "Fixture seed replaced")
        else:
            require(info.st_uid == 0, "Unsafe non-seed fixture ownership")
    require(seed_identity(fd) == before, "Fixture seed identity or content changed")
    info = os.fstat(fd)
    changed = info.st_uid != 0 or info.st_gid != 0
    if changed:
        os.fchown(fd, 0, 0)
    require(
        os.fstat(fd).st_uid == 0
        and os.fstat(fd).st_gid == 0
        and seed_identity(fd) == before,
        "Fixture seed ownership restoration failed",
    )
    check_directory(directory)
    return changed


class BootLimits(NamedTuple):
    size: int
    timeout: int
    shutdown_timeout: int
    nonce: str = ""


def boot_test(
    name: str, identity: str, host: str, reviewed: str, limits: BootLimits
) -> dict[str, object]:
    size, timeout, shutdown_timeout, nonce = limits
    require(
        nonce == "" or re.fullmatch(r"[0-9a-f]{64}", nonce) is not None,
        "Invalid worker probe identity",
    )
    require(
        16 <= size <= 128 and 30 <= timeout <= 600 and 15 <= shutdown_timeout <= 180,
        "Invalid boot acceptance bounds",
    )
    boot_preflight(name, identity, host, reviewed, size)
    # The prepared fixture's root-owned seed source must agree with the
    # requested probe. Ordinary boot approval is not worker approval.
    verify_probe_seed(ROOT / name / "user-data.yml", nonce)
    # Never start after a changed host, domain or disk preflight. Exclusive lab
    # management is required, as with the existing retirement operation.
    check_host(host)
    require(
        virsh("list", "--all", "--uuid").split() == [identity]
        and virsh("domstate", identity) == "shut off"
        and not virsh("list", "--all", "--autostart", "--uuid")
        and hashlib.sha256(
            virsh("dumpxml", "--inactive", identity).encode()
        ).hexdigest()
        == reviewed,
        "Fixture changed before boot",
    )
    directory = ROOT / name
    fd = os.open(directory / "seed.iso", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = seed_identity(fd)
        info = os.fstat(fd)
        require(
            info.st_uid == 0 and info.st_gid == 0, "Require root-owned seed before boot"
        )
        try:
            observation = observe_console(identity, name, timeout, nonce)
        finally:
            stop_after_boot(identity, shutdown_timeout)
        check_host(host)
        require(
            virsh("list", "--all", "--uuid").split() == [identity]
            and virsh("domstate", identity) == "shut off"
            and not virsh("list", "--all", "--autostart", "--uuid")
            and hashlib.sha256(
                virsh("dumpxml", "--inactive", identity).encode()
            ).hexdigest()
            == reviewed,
            "Unexpected post-boot fixture state",
        )
        require(
            virsh("domstate", identity, "--reason") == "shut off (shutdown)",
            "Guest stopped without a verified normal shutdown reason",
        )
        restored = restore_stopped_seed(directory, fd, before)
        require(
            observation.ready,
            "Serial boot acceptance not established; fixture is stopped; "
            + observation.summary(),
        )
    finally:
        os.close(fd)
    return {
        "uuid": identity,
        "status": "stopped",
        "fixed_worker_probe_verified": bool(nonce),
        "seed_ownership_restored": restored,
        "changed": True,
        "cloud_init_finished": True,
        "serial_login_seen": True,
        "shutdown_verified": True,
        "worker_authorized": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("uuid")
    parser.add_argument("host_uuid")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--teardown", action="store_true")
    actions.add_argument("--boot", action="store_true")
    actions.add_argument("--prepare-worker", action="store_true")
    parser.add_argument("--reviewed-definition-sha256", default="")
    parser.add_argument("--disk-gib", type=int, default=16)
    parser.add_argument("--boot-timeout", type=int, default=300)
    parser.add_argument("--shutdown-timeout", type=int, default=90)
    parser.add_argument("--worker-probe-nonce", default="")
    args = parser.parse_args()
    try:
        if args.prepare_worker:
            require(os.geteuid() == 0, "Require authorized privilege escalation")
            check_host(args.host_uuid)
            require(
                not virsh("list", "--all", "--uuid"),
                "Worker preparation requires an empty lab",
            )
            result = {"status": "empty", "changed": False}
        elif args.boot:
            result = boot_test(
                args.name,
                args.uuid,
                args.host_uuid,
                args.reviewed_definition_sha256,
                BootLimits(
                    args.disk_gib,
                    args.boot_timeout,
                    args.shutdown_timeout,
                    args.worker_probe_nonce,
                ),
            )
        else:
            result = lifecycle(args.name, args.uuid, args.host_uuid, args.teardown)
        print(json.dumps(result))
    except (ValueError, OSError, subprocess.SubprocessError, ET.ParseError) as exc:
        parser.exit(1, "Lifecycle stopped: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
