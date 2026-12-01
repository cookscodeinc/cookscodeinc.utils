# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fixed offline computation for a newly prepared, trusted guest fixture."""

import hashlib
import os
import re
import socket
import sys


def probe(nonce: str) -> str:
    if re.fullmatch(r"[0-9a-f]{64}", nonce) is None:
        raise ValueError("Invalid probe identity")
    if (
        os.getuid() != 65534
        or os.geteuid() != 65534
        or os.getgid() != 65534
        or os.getegid() != 65534
        or not set(os.getgroups()) <= {65534}
    ):
        raise ValueError("Require unprivileged fixture identity")
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise ValueError("Unexpected network interface")
    digest = hashlib.sha256(("offline-worker-v1:" + nonce).encode("ascii")).hexdigest()
    return "COOKSCODEINC_WORKER_PROBE_V1 " + nonce + " " + digest


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Require a fixed probe identity")
    print(probe(sys.argv[1]), flush=True)
