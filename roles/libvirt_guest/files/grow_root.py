# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Give the root file system of the guest this runs in all the room of its disk. Needs root in the guest.

Usage: python3 -I -B - inspect|grow UUID BYTES < grow_root.py

UUID is the guest's own, BYTES the size its disk has on the host (inspect: will have). Only plain words, so that the
same command passes through SSH unchanged.
inspect changes nothing and names everything in the way. grow waits until the guest sees the new size, then grows the
root partition (growpart) and its ext4 file system (resize2fs) while they are in use, each only when there is room
behind it. Nothing is moved or deleted.
Prints JSON: changed, and the size of the root file system before and after.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

SYS = Path("/sys")
SECTOR = 512  # sysfs counts in these, whatever the disk's own sectors are
GIB = 1024**3
SEEN_IN = 30  # seconds the guest may take to see the new size


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def run(*argv, allowed=(0,)):
    # growpart keeps its copy of the partition table in TMPDIR: /run is in memory, so a full disk is no obstacle.
    env = {**os.environ, "LC_ALL": "C", "TMPDIR": "/run"}
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=600, env=env)
    output = f"{done.stdout}\n{done.stderr}".strip()
    require(done.returncode in allowed, f"{argv[0]}: {output}")
    return done.stdout


def root_number():
    """The kernel's number of the device that holds /."""
    number = os.stat("/").st_dev
    return f"{os.major(number)}:{os.minor(number)}"


def number_in(path):
    return int(path.read_text(encoding="ascii"))


def size(device):
    return number_in(device / "size") * SECTOR


def file_system(partition):
    """(number of blocks, bytes in a block) of the ext4 file system on a partition."""
    text = run("dumpe2fs", "-h", f"/dev/{partition.name}")
    found = [re.search(rf"^Block {what}:\s+(\d+)$", text, re.M) for what in ("count", "size")]
    require(all(found), "dumpe2fs did not name the size of the root file system")
    return tuple(int(match.group(1)) for match in found)


def look(uuid, wanted):
    """(disk, root partition, everything that is in the way)."""
    own = (SYS / "class/dmi/id/product_uuid").read_text(encoding="ascii").strip().lower()
    require(own == uuid.lower(), f"This is the guest {own}, not {uuid}")
    partition = (SYS / "dev/block" / root_number()).resolve()
    require((partition / "partition").is_file(), "The root file system is not directly on a partition of the disk")
    disk = partition.parent
    problems = [
        f"The program {name} is missing"
        for name in ("growpart", "resize2fs", "dumpe2fs", "findmnt")
        if not shutil.which(name)
    ]
    if shutil.which("findmnt"):
        kind = run("findmnt", "-n", "-o", "FSTYPE", "/").strip()
        if kind != "ext4":
            problems.append(f"The root file system is {kind}; only ext4 is grown")
    start = number_in(partition / "start")
    if any(number_in(other.parent / "start") > start for other in disk.glob("*/partition")):
        problems.append("Another partition lies behind the root partition")
    if size(disk) > wanted:
        problems.append(f"The guest's root disk has {size(disk)} bytes, more than the {wanted} it should get")
    return disk, partition, problems


def grow(disk, partition, wanted):
    deadline = time.monotonic() + SEEN_IN
    while size(disk) != wanted:
        require(
            time.monotonic() < deadline,
            f"The guest sees a root disk of {size(disk)} bytes, not of {wanted}",
        )
        time.sleep(1)
    before, block = file_system(partition)
    old = size(partition)
    # 0: grown; 1: NOCHANGE, there is no room behind the partition.
    run("growpart", f"/dev/{disk.name}", str(number_in(partition / "partition")), allowed=(0, 1))
    after = before
    if size(partition) // block > before:
        run("resize2fs", f"/dev/{partition.name}")
        after, block = file_system(partition)
    # What lies before the root partition is not its room: Ubuntu 24.04 has a /boot of 1 GiB there.
    room = wanted - number_in(partition / "start") * SECTOR
    # ext4 may leave a last piece smaller than one of its block groups unused.
    for name, has, of in (("partition", size(partition), room), ("file system", after * block, size(partition))):
        require(of - has < GIB // 4, f"The root {name} has {has} bytes of {of}")
    return size(partition) != old or after != before, before * block, after * block


def main(argv):
    require(len(argv) == 3 and argv[0] in ("inspect", "grow"), "Usage: see the top")
    action, uuid, wanted = argv[0], argv[1], int(argv[2])
    disk, partition, problems = look(uuid, wanted)
    require(not problems, "; ".join(problems))
    if action == "inspect":
        print(json.dumps({"changed": False}))
        return
    changed, before, after = grow(disk, partition, wanted)
    print(json.dumps({"changed": changed, "before_gib": round(before / GIB, 1), "after_gib": round(after / GIB, 1)}))


if __name__ == "__main__":
    os.environ["PATH"] = f"{os.environ.get('PATH', '')}:/usr/sbin:/usr/bin:/sbin:/bin"
    try:
        main(sys.argv[1:])
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"The root disk cannot grow: {error}")
