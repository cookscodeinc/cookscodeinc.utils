# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give one existing libvirt guest another number of vCPUs and amount of memory.

Usage: resize_guest.py inspect|apply JSON

JSON: uri, name, uuid, host_uuid, vcpus, memory_mib, reserve_mib, shutdown_timeout, start, lock.

inspect changes nothing. apply holds the host's libvirt lifecycle lock for the whole change: it asks the guest to
shut down (never by force), changes only the memory and vCPU count of its definition and starts it again. A guest
that was off is started only with "start". When the new definition is refused or does not start, the old one is put
back and started.
Prints JSON: changed, state, before and after.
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


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def virsh(uri, *args, data=None):
    done = subprocess.run(
        ["virsh", "-c", uri, *args],
        input=data,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env={**os.environ, "LC_ALL": "C"},
    )
    require(done.returncode == 0, f"virsh {args[0]}: {(done.stderr or done.stdout).strip()}")
    return done.stdout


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

    def check(self):
        """The exact guest on the exact host, running or off, and room for its new size."""
        want = self.want
        host = ET.fromstring(self.virsh("capabilities")).findtext("host/uuid")
        require(not want["host_uuid"] or host == want["host_uuid"], "Wrong host")
        require(
            self.virsh("domuuid", want["name"]).strip() == want["uuid"],
            f"{want['name']} is not the guest {want['uuid']}",
        )
        state, xml = self.state(), self.definition()
        require(state in ("running", "shut off"), f"The guest is in state '{state}'")
        info = self.virsh("dominfo", want["uuid"])
        require(
            not re.search(r"^Managed save:\s+yes$", info, re.M),
            "The guest has a saved state",
        )
        before = size(xml)
        if before != self.target:
            require(
                self.target[0] <= os.cpu_count(),
                f"The host has {os.cpu_count()} CPU threads, fewer than {self.target[0]}",
            )
            # A running guest gives its present memory back before it gets the new one.
            free = available_mib() + (before[1] // 1024 if state == "running" else 0)
            need = want["memory_mib"] + want["reserve_mib"]
            require(
                free >= need,
                f"The host has {free} MiB for this guest; {want['memory_mib']} MiB plus {want['reserve_mib']} MiB "
                "kept for the host do not fit",
            )
        return state, xml, before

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
    require(len(argv) == 2 and argv[0] in ("inspect", "apply"), "Usage: see the top")
    want = json.loads(argv[1])
    # Ansible may hand every templated value over as a string.
    for key in ("vcpus", "memory_mib", "reserve_mib", "shutdown_timeout"):
        want[key] = int(want[key])
    want["start"] = str(want["start"]).lower() == "true"
    guest = Guest(want)
    lock = hold_lock(Path(want["lock"])) if argv[0] == "apply" else None
    try:
        state, xml, before = guest.check()
        changed = before != guest.target
        if changed and argv[0] == "apply":
            guest.change(state, xml)
    finally:
        if lock is not None:
            os.close(lock)
    print(
        json.dumps(
            {
                "changed": changed,
                "state": state,
                "before": {"vcpus": before[0], "memory_mib": before[1] // 1024},
                "after": {"vcpus": want["vcpus"], "memory_mib": want["memory_mib"]},
            }
        )
    )


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError, ET.ParseError) as error:
        sys.exit(f"Resize refused: {error}")
