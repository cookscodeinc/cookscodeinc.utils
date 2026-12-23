# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""On a guest: wait until it has no work, then stop and disable the services that take new work.

Usage: drain_guest.py JSON

JSON: idle (command; no output means no work), units, timeout (seconds).

The command is asked several times a second, so the short gap between two pieces of work is enough. Nothing is
stopped while there is work, or when the time runs out.
"""

import json
import subprocess
import sys
import time


def drain(want):
    deadline = time.monotonic() + want["timeout"]
    while want["idle"]:
        done = subprocess.run(want["idle"], capture_output=True, text=True, timeout=60, check=False)
        if done.returncode != 0:
            raise ValueError(f"{want['idle'][0]} failed: {done.stderr.strip()}")
        if not done.stdout.strip():
            break
        if time.monotonic() > deadline:
            raise ValueError(f"The guest still had work after {want['timeout']} seconds; nothing was stopped")
        time.sleep(0.3)
    if want["units"]:
        subprocess.run(["systemctl", "disable", "--now", *want["units"]], check=True)


if __name__ == "__main__":
    try:
        drain(json.loads(sys.argv[1]))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Drain refused: {error}")
