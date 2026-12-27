# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give one existing libvirt guest another number of vCPUs, amount of memory and a larger disk.

Usage: resize_guest.py inspect|grow|apply JSON

JSON: uri, name, uuid, host_uuid, cpu_memory, vcpus, memory_mib, reserve_mib, disk_gib, disk_reserve_gib,
shutdown_timeout, start, lock. Without cpu_memory the vCPUs and memory stay as they are; disk_gib 0 leaves the disk.

inspect changes nothing and lists in "obstacles" everything that is in the way. The other two hold the host's libvirt
lifecycle lock (lock, its file; empty when the run that calls this holds it) for the whole change and refuse with those
obstacles.
grow makes the guest's one disk larger, never smaller: of a running guest while it runs, of a guest that is off in its
file. Nothing in the disk is moved or deleted.
apply asks the guest to shut down (never by force), changes only the memory and vCPU count of its definition and starts
it again. A guest that was off is started only with "start". When the new definition is refused or does not start, the
old one is put back and started.
Prints JSON: changed, restart (the vCPUs or memory differ), state, before, after, disk and obstacles.
"""

import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

GIB = 1024**3


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def run(name, argv, data=None):
    done = subprocess.run(
        argv,
        input=data,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    require(done.returncode == 0, f"{name}: {(done.stderr or done.stdout).strip()}")
    return done.stdout


def virsh(uri, *args, data=None):
    return run(f"virsh {args[0]}", ["virsh", "-c", uri, *args], data)


def size(xml):
    """(vCPUs, memory in KiB) of a definition; libvirt prints memory in KiB."""
    root = ET.fromstring(xml)
    memory, vcpu = root.find("memory"), root.find("vcpu")
    require(memory is not None and vcpu is not None, "No memory or vCPU count")
    require(memory.get("unit", "KiB") == "KiB", "Memory is not given in KiB")
    return int(vcpu.text), int(memory.text)


def resized(xml, vcpus, memory_kib):
    """The same definition, byte for byte, except its memory, vCPU count and CPU topology."""
    root = ET.fromstring(xml)
    for path, what in (
        ("vcpus", "individually managed vCPUs"),
        ("cpu/numa", "NUMA cells"),
        ("maxMemory", "memory slots"),
        ("cputune/vcpupin", "pinned vCPUs"),
    ):
        require(
            root.find(path) is None,
            f"The guest has {what}; resize it by hand",
        )
    edits = [
        (r"<memory [^>]*>\d+</memory>", f"<memory unit='KiB'>{memory_kib}</memory>", 1),
        (
            r"<currentMemory [^>]*>\d+</currentMemory>",
            f"<currentMemory unit='KiB'>{memory_kib}</currentMemory>",
            0,
        ),
        (
            r"<vcpu(?: [^>]*)?>\d+</vcpu>",
            f"<vcpu placement='static'>{vcpus}</vcpu>",
            1,
        ),
        (
            r"<topology [^>]*/>",
            f"<topology sockets='1' cores='{vcpus}' threads='1'/>",
            0,
        ),
    ]
    for pattern, new, at_least in edits:
        found = len(re.findall(pattern, xml))
        require(at_least <= found <= 1, f"Unexpected definition: {found} of {pattern}")
        xml = re.sub(pattern, new, xml)
    require(size(xml) == (vcpus, memory_kib), "The new definition has another size")
    return xml


def only_disk(xml):
    """(file, device name) of the one disk of a definition; CD drives do not count."""
    disks = [disk for disk in ET.fromstring(xml).findall("devices/disk") if disk.get("device", "disk") == "disk"]
    require(len(disks) == 1, f"The guest has {len(disks)} disks, not one; grow them by hand")
    driver, source, target = (disks[0].find(name) for name in ("driver", "source", "target"))
    require(
        disks[0].get("type") == "file"
        and driver is not None
        and driver.get("type") == "qcow2"
        and source is not None
        and source.get("file", "").startswith("/")
        and target is not None,
        "The guest's disk is not a qcow2 file; grow it by hand",
    )
    return source.get("file"), target.get("dev")


def gib(size):
    return f"{size / GIB:.1f}".removesuffix(".0")


def hold_lock(path):
    """The root-owned lock every libvirt lifecycle change on this host takes (libvirt_network/lifecycle_lock.py)."""
    path.parent.mkdir(mode=0o700, exist_ok=True)
    meta = path.parent.lstat()
    require(
        stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.geteuid() and stat.S_IMODE(meta.st_mode) == 0o700,
        "Untrusted host lifecycle lock directory",
    )
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    meta = os.fstat(fd)
    require(
        stat.S_ISREG(meta.st_mode)
        and meta.st_uid == os.geteuid()
        and stat.S_IMODE(meta.st_mode) == 0o600
        and meta.st_nlink == 1,
        "Untrusted host lifecycle lock file",
    )
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise ValueError("Another libvirt lifecycle change is running; nothing was changed") from None
    return fd


def available_mib():
    text = Path("/proc/meminfo").read_text(encoding="ascii")
    return int(re.search(r"^MemAvailable:\s+(\d+) kB$", text, re.M).group(1)) // 1024


class Guest:
    def __init__(self, want):
        self.want = want
        self.target = (want["vcpus"], want["memory_mib"] * 1024)

    def virsh(self, *args, **kwargs):
        return virsh(self.want["uri"], *args, **kwargs)

    def state(self):
        return self.virsh("domstate", self.want["uuid"]).strip()

    def definition(self):
        return self.virsh("dumpxml", "--inactive", "--security-info", self.want["uuid"])

    def capacity(self, device):
        """The size in bytes that the guest sees, of a guest that runs or is off."""
        found = re.search(r"^Capacity:\s+(\d+)$", self.virsh("domblkinfo", self.want["uuid"], device), re.M)
        require(found, "libvirt did not name the size of the guest's disk")
        return int(found.group(1))

    def disk(self, state, xml):
        """The disk's file, device and present size; refuses what is in the way of its new one."""
        path, device = only_disk(xml)
        if state == "running":
            require(
                only_disk(self.virsh("dumpxml", self.want["uuid"])) == (path, device),
                "The running guest uses another disk than its definition names",
            )
        now, target = self.capacity(device), self.want["disk_gib"] * GIB
        require(
            now <= target,
            f"The disk has {gib(now)} GiB, more than the {self.want['disk_gib']} GiB asked for. A disk only grows: "
            "a smaller one would cut off what is stored at its end",
        )
        if now < target:
            require(
                not self.virsh("snapshot-list", self.want["uuid"], "--name").strip(),
                "The guest has snapshots; its disk does not grow while they exist",
            )
            # The file holds only what the guest has written so far. The host must have room for all of it, on the
            # file system the file is really on (links and mounts are followed).
            used, room = os.stat(path).st_blocks * 512, os.statvfs(path)
            free, reserve = room.f_bavail * room.f_frsize, self.want["disk_reserve_gib"] * GIB
            largest = (free + used - reserve) // GIB
            require(
                target <= largest * GIB,
                f"The file system of {path} has {gib(free)} GiB free. Filled to {self.want['disk_gib']} GiB the disk "
                f"would take {gib(target - used)} GiB more, and {self.want['disk_reserve_gib']} GiB are kept for the "
                "host. "
                + (f"The largest size that fits is {largest} GiB" if largest * GIB > now else "No larger size fits"),
            )
        return {"file": path, "device": device, "bytes": now, "changed": now != target}

    def grow(self, state, disk):
        target = self.want["disk_gib"] * GIB
        if state == "running":
            self.virsh("blockresize", self.want["uuid"], disk["device"], f"{target}B")
        else:
            run("qemu-img resize", ["qemu-img", "resize", "-f", "qcow2", disk["file"], str(target)])
        require(self.capacity(disk["device"]) == target, "The disk has another size than asked for")

    def check(self):
        """The exact guest on the exact host, and everything in the way of its new size."""
        want = self.want
        host = ET.fromstring(self.virsh("capabilities")).findtext("host/uuid")
        require(not want["host_uuid"] or host == want["host_uuid"], "Wrong host")
        require(
            self.virsh("domuuid", want["name"]).strip() == want["uuid"],
            f"{want['name']} is not the guest {want['uuid']}",
        )
        state, xml = self.state(), self.definition()
        obstacles = []
        if state not in ("running", "shut off"):
            obstacles.append(f"The guest is in state '{state}'")
        if re.search(r"^Managed save:\s+yes$", self.virsh("dominfo", want["uuid"]), re.M):
            obstacles.append("The guest has a saved state")
        before, disk = size(xml), None
        if not want["cpu_memory"]:
            self.target = before
        if before != self.target:
            if self.target[0] > os.cpu_count():
                obstacles.append(f"The host has {os.cpu_count()} CPU threads, fewer than {self.target[0]}")
            # A running guest gives its present memory back before it gets the new one.
            free = available_mib() + (before[1] // 1024 if state == "running" else 0)
            need = want["memory_mib"] + want["reserve_mib"]
            if free < need:
                obstacles.append(
                    f"The host has {free} MiB for this guest; {want['memory_mib']} MiB plus {want['reserve_mib']} MiB "
                    "kept for the host do not fit"
                )
            try:
                resized(xml, *self.target)
            except ValueError as error:
                obstacles.append(str(error))
        if want["disk_gib"]:
            try:
                disk = self.disk(state, xml)
            except ValueError as error:
                obstacles.append(str(error))
        return state, xml, before, disk, obstacles

    def stop(self):
        self.virsh("shutdown", self.want["uuid"], "--mode", "acpi")
        deadline = time.monotonic() + self.want["shutdown_timeout"]
        while self.state() != "shut off":
            require(
                time.monotonic() < deadline,
                f"The guest did not shut down in {self.want['shutdown_timeout']} seconds. It was not forced and its "
                "size was not changed",
            )
            time.sleep(1)

    def change(self, state, xml):
        new = resized(xml, *self.target)
        start = state == "running" or self.want["start"]
        if state == "running":
            self.stop()
            require(self.definition() == xml, "The definition changed meanwhile")
        try:
            self.virsh("define", "/dev/stdin", data=new)
            require(size(self.definition()) == self.target, "libvirt kept another size")
            if start:
                self.virsh("start", self.want["uuid"])
        except (ValueError, subprocess.SubprocessError) as error:
            self.virsh("define", "/dev/stdin", data=xml)
            if start and self.state() == "shut off":
                self.virsh("start", self.want["uuid"])
            raise ValueError(f"The old size was put back: {error}") from error


def main(argv):
    require(len(argv) == 2 and argv[0] in ("inspect", "grow", "apply"), "Usage: see the top")
    want = json.loads(argv[1])
    # Ansible may hand every templated value over as a string.
    for key in ("vcpus", "memory_mib", "reserve_mib", "disk_gib", "disk_reserve_gib", "shutdown_timeout"):
        want[key] = int(want[key])
    for key in ("start", "cpu_memory"):
        want[key] = str(want[key]).lower() == "true"
    guest = Guest(want)
    lock = hold_lock(Path(want["lock"])) if argv[0] != "inspect" and want["lock"] else None
    try:
        state, xml, before, disk, obstacles = guest.check()
        restart, larger = before != guest.target, bool(disk and disk["changed"])
        require(argv[0] == "inspect" or not obstacles, "; ".join(obstacles))
        if larger and argv[0] == "grow":
            guest.grow(state, disk)
        if restart and argv[0] == "apply":
            guest.change(state, xml)
    finally:
        if lock is not None:
            os.close(lock)
    print(
        json.dumps(
            {
                "changed": restart or larger,
                "restart": restart,
                "state": state,
                "before": {"vcpus": before[0], "memory_mib": before[1] // 1024},
                "after": {"vcpus": guest.target[0], "memory_mib": guest.target[1] // 1024},
                "disk": disk,
                "obstacles": obstacles,
            }
        )
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError, ET.ParseError) as error:
        sys.exit(f"Resize refused: {error}")
