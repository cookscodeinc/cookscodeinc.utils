# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Publish only the fixed offline probe result to the guest serial console."""

import hashlib
import os
import re
import stat
import subprocess
import sys


def report(nonce: str) -> None:
    if os.geteuid() != 0 or re.fullmatch(r"[0-9a-f]{64}", nonce) is None:
        raise ValueError("Require the fixed guest report invocation")
    expected = (
        "COOKSCODEINC_WORKER_PROBE_V1 "
        + nonce
        + " "
        + hashlib.sha256(("offline-worker-v1:" + nonce).encode("ascii")).hexdigest()
        + "\n"
    ).encode("ascii")
    # The calculation still runs unprivileged with no serial-device access
    # grant. Only this fixed root-owned reporter opens the guest console.
    result = subprocess.run(
        [
            "/usr/sbin/runuser",
            "-u",
            "nobody",
            "--",
            "/usr/bin/python3",
            "-I",
            "/usr/local/lib/cookscodeinc-worker-probe.py",
            nonce,
        ],
        check=True,
        stdout=subprocess.PIPE,
        timeout=15,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
    )
    if result.stdout != expected:
        raise ValueError("Unexpected fixed worker result")
    # Preserve the exact result in cloud-init output as independent evidence.
    sys.stdout.write(expected.decode("ascii"))
    sys.stdout.flush()
    fd = os.open(
        "/dev/ttyS0",
        os.O_WRONLY | os.O_NOCTTY | os.O_NOFOLLOW | os.O_NONBLOCK,
    )
    try:
        info = os.fstat(fd)
        if not stat.S_ISCHR(info.st_mode) or not os.isatty(fd):
            raise ValueError("Unexpected guest serial device")
        # Start a new line even if a login prompt was already printed.
        frame = b"\n" + expected
        if os.write(fd, frame) != len(frame):
            raise ValueError("Incomplete guest serial result")
    finally:
        os.close(fd)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Require one fixed probe identity")
    report(sys.argv[1])
