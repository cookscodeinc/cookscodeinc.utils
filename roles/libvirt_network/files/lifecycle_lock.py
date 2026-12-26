# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Verify the root-held host transaction lock, without acquiring or changing it.

Without an argument: a process this run descends from holds the lock (the recovery, a launcher). With a run's number:
the holder that run_lock.py started for this run has it.
"""

import json
import os
import re
import socket
import stat
import sys
from pathlib import Path

LOCK = Path("/run/cookscodeinc-libvirt-lifecycle/host.lock")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def ancestry(pid, proc):
    """Yield ancestor process identities without following arbitrary user paths."""
    seen = set()
    while pid > 1:
        check(pid not in seen and len(seen) < 100, "Unexpected process ancestry")
        seen.add(pid)
        status = proc / str(pid) / "status"
        fields = {}
        for line in status.read_text(encoding="ascii").splitlines():
            key, _, value = line.partition(":")
            if key in {"PPid", "Uid"}:
                fields[key] = list(map(int, value.split()))
        (parent,) = fields["PPid"]
        yield pid, fields["Uid"]
        # PPid 0 marks the top of the visible tree (a PID-namespace boundary); the walk ends there.
        check(parent >= 0, "Unexpected process ancestry")
        pid = parent


def exclusive_holders(rows, device):
    """Find non-waiting flock owners of exactly the expected device and inode."""
    for row in rows.splitlines():
        parts = row.split()
        if len(parts) != 8 or parts[1:4] != ["FLOCK", "ADVISORY", "WRITE"]:
            continue
        major, minor, inode = parts[5].split(":")
        if (int(major, 16), int(minor, 16), int(inode)) == device:
            if parts[6:] == ["0", "EOF"]:
                yield int(parts[4])


def verify_run(lock, proc, expected_uid, run):
    """The holder of this run answers, and it is the process that has the lock."""
    group = re.search(
        r"^0::(/.*/session-[^/]+[.]scope)$",
        (proc / "self/cgroup").read_text(encoding="ascii"),
        re.M,
    )
    request = {
        "do": "check",
        "run": run,
        "watch": "scope:" + group.group(1) if group else "",
    }
    with socket.socket(socket.AF_UNIX) as line:
        line.settimeout(10)
        try:
            line.connect(str(lock.parent / "run.sock"))
            line.sendall(json.dumps(request).encode() + b"\n")
            answer = json.loads(line.makefile().readline())
        except (OSError, ValueError):
            answer = {"mine": False}
    check(answer["mine"], "This run does not hold the host lifecycle lock any more")
    verify_lock(lock, proc, expected_uid, answer["holder"])


def verify_lock(lock, proc, expected_uid, parent):
    directory = lock.parent.lstat()
    check(
        stat.S_ISDIR(directory.st_mode)
        and stat.S_IMODE(directory.st_mode) == 0o700
        and directory.st_uid == expected_uid,
        "Untrusted lifecycle lock directory",
    )
    fd = os.open(lock, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        current = os.fstat(fd)
        check(
            stat.S_ISREG(current.st_mode)
            and stat.S_IMODE(current.st_mode) == 0o600
            and current.st_uid == expected_uid
            and current.st_nlink == 1,
            "Untrusted lifecycle lock file",
        )
        device = (os.major(current.st_dev), os.minor(current.st_dev), current.st_ino)
        holders = list(
            exclusive_holders((proc / "locks").read_text(encoding="ascii"), device)
        )
        check(len(holders) == 1, "Exclusive host lifecycle lock is not held")
        for pid, uids in ancestry(parent, proc):
            if pid == holders[0]:
                check(
                    uids == [expected_uid] * 4, "Host lifecycle lock owner is untrusted"
                )
                return
        raise ValueError("Host lifecycle lock is not held by this transaction")
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        check(os.geteuid() == 0, "Root-owned lifecycle transaction required")
        if sys.argv[1:] and sys.argv[1]:
            verify_run(LOCK, Path("/proc"), 0, sys.argv[1])
        else:
            verify_lock(LOCK, Path("/proc"), 0, os.getppid())
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"Lifecycle lock refused: {error}")
