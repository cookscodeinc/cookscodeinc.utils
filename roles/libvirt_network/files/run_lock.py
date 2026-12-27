# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hold the host's libvirt lifecycle lock for one run of Ansible that reaches this host by SSH or runs on it.

Usage, as root:
  run_lock.py take RUN WAIT IDLE   start a holder for the run and wait until it has the lock
  run_lock.py release RUN          end it
  run_lock.py hold RUN IDLE WATCH  the holder itself, started by take through systemd-run

A play over SSH is a new process for every task, so none of them can hold the lock from one task to the next. The holder
does, outside the SSH session, and gives it up when the run is over or dead. It watches where the run came from (WATCH):
- "pid:NUMBER:START": the ansible-playbook process, when Ansible runs on this host itself. Nothing else counts then: the
  shell it was typed in lives on when it dies, and that shell's SSH session with it;
- "scope:PATH": the control group systemd gives an SSH session, when Ansible reaches this host by SSH. A command of the run
  is at work while the connection is there (sshd) and something else that began after the lock was taken. sshd alone says
  nothing: Ansible keeps its connection open after it ends. Without sshd the connection is gone, and what is left in the
  session is only something that was left behind. An older process is not the run's, such as the shell of somebody who
  shares the connection.
When there was no sign for IDLE seconds, the holder ends. The lock is never taken again for the same run: the next check
(lifecycle_lock.py with the run's number) then refuses.
"""

import fcntl
import json
import os
import re
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

TOO_LATE = socket.timeout  # before Python 3.10 this is not TimeoutError

FOLDER = Path("/run/cookscodeinc-libvirt-lifecycle")
OWNER = 0
CGROUPS = Path("/sys/fs/cgroup")
UNIT = "cookscodeinc-libvirt-run-lock-"
SSHD = {"sshd", "sshd-session", "sshd-auth"}
BUSY = 3


def ask(request, seconds=10):
    """Send one request to the holder; None when there is none."""
    with socket.socket(socket.AF_UNIX) as line:
        line.settimeout(seconds)
        try:
            line.connect(str(FOLDER / "run.sock"))
            line.sendall(json.dumps(request).encode() + b"\n")
            return json.loads(line.makefile().readline())
        except (FileNotFoundError, ConnectionError, TOO_LATE, ValueError):
            return None


def started(pid):
    """When a process started (field 22 of its stat): a number that is given to another process later has another one.

    Nothing for one that is dead and only waits for its parent to notice (state Z or X).
    """
    try:
        fields = (
            Path("/proc", str(pid), "stat")
            .read_text(encoding="ascii", errors="replace")
            .rpartition(")")[2]
            .split()
        )
        return "" if fields[0] in "ZX" else fields[19]
    except (OSError, IndexError):
        return ""


def origin():
    """Where this task came from: Ansible on this host, or an SSH session."""
    pid, found = os.getppid(), 0
    while pid > 1:
        words = Path("/proc", str(pid), "cmdline").read_bytes().split(b"\0")
        if any(os.path.basename(word) == b"ansible-playbook" for word in words[:3]):
            found = pid  # the outermost one: its workers are copies of it
        fields = Path("/proc", str(pid), "status").read_text(
            encoding="ascii", errors="replace"
        )
        pid = int(re.search(r"^PPid:\s+(\d+)", fields, re.M).group(1))
    if found:
        return f"pid:{found}:{started(found)}"
    group = re.search(
        r"^0::(/.*/session-[^/]+\.scope)$",
        Path("/proc/self/cgroup").read_text(encoding="ascii"),
        re.M,
    )
    if not group:
        sys.exit(
            "this run came neither from Ansible on this host nor through an SSH session of systemd; the lock was not taken"
        )
    return "scope:" + group.group(1)


def at_work(watch, since=0):
    kind, _, where = watch.partition(":")
    if kind == "pid":
        pid, _, start = where.partition(":")
        return bool(start) and started(pid) == start
    try:
        pids = (
            (CGROUPS / where.lstrip("/") / "cgroup.procs")
            .read_text(encoding="ascii")
            .split()
        )
    except OSError:
        return False
    connected = command = False
    for pid in pids:
        try:
            name = Path("/proc", pid, "comm").read_text(
                encoding="utf-8", errors="replace"
            )
        except OSError:
            continue
        if name.strip() in SSHD:
            connected = True
        elif int(started(pid) or -1) >= since:
            command = True
    return connected and command


def this_unit():
    """The name systemd-run gave this holder, for whoever has to look at it."""
    group = Path("/proc/self/cgroup").read_text(encoding="ascii")
    return group.strip().rpartition("/")[2]


def hold(run, idle, watch):
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    info = FOLDER.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o700
        or info.st_uid != OWNER
    ):
        sys.exit(f"{FOLDER} is not a folder only root can use")
    lock = os.open(
        FOLDER / "host.lock",
        os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
        0o600,
    )
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(BUSY)
    # Only the owner of the lock may take the socket's place, so an old one is nobody's.
    path = FOLDER / "run.sock"
    path.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as door:
        door.bind(str(path))
        path.chmod(0o600)
        door.listen()
        door.settimeout(1)
        watched, last = {watch}, time.monotonic()
        since, unit = int(started(os.getpid())), this_unit()
        while True:
            if any(at_work(item, since) for item in watched):
                last = time.monotonic()
            elif time.monotonic() - last >= idle:
                break
            try:
                line, _ = door.accept()
            except socket.timeout:  # noqa: UP041 - before Python 3.10 they are two
                continue
            with line:
                line.settimeout(5)
                try:
                    request = json.loads(line.makefile().readline())
                    mine = request.get("run") == run
                    line.sendall(
                        json.dumps(
                            {
                                "mine": mine,
                                "holder": os.getpid(),
                                "unit": unit,
                                "quiet": round(time.monotonic() - last),
                                "idle": idle,
                            }
                        ).encode()
                        + b"\n"
                    )
                except (OSError, ValueError, AttributeError):
                    continue
            if mine and request.get("do") == "release":
                break
            if mine:
                last = time.monotonic()
                # Each task of a run over SSH can come in a session of its own. For Ansible on this host its process is enough.
                if request.get("watch") and watch.startswith("scope:"):
                    watched.add(request["watch"])
    path.unlink(missing_ok=True)


def held_by(answer, wait):
    """What to say when the lock was not to be had."""
    if not answer:
        return (
            f"the host's libvirt lock ({FOLDER / 'host.lock'}) has been held for {wait} seconds by the recovery of the VMs or one "
            "of their launchers. Wait until it is through, then start this run again. This shows who has it: "
            f"sudo fuser -v {FOLDER / 'host.lock'}"
        )
    unit, quiet = answer["unit"], answer["quiet"]
    if quiet > 5:  # a run that is there gives a sign every second
        state = (
            f"That run gave its last sign {quiet} seconds ago; {answer['idle']} seconds after it the lock is given back by "
            "itself. Start this run again then"
        )
    else:
        state = "That run is still at work. Start this one again when it is through"
    return (
        f"another run has held this host's libvirt lock for {wait} seconds, as the unit {unit}. {state}. When you are sure "
        f"that no run is at work any more, this gives the lock back at once: sudo systemctl stop {unit}"
    )


def take(run, wait, idle):
    # This program came as an argument (python3 -c), and so it goes on.
    source = Path("/proc/self/cmdline").read_bytes().split(b"\0")[4].decode()
    watch, until = origin(), time.monotonic() + wait
    while True:
        unit = f"{UNIT}{run[:8]}-{int(time.monotonic() * 1000)}"
        command = [
            "systemd-run",
            "--quiet",
            "--collect",
            f"--unit={unit}",
            # Else systemctl shows this whole program as the unit's description.
            f"--description=The host's libvirt lock, held for the run {run[:8]} of Ansible",
            "--",
            "/usr/bin/python3",
            "-I",
            "-B",
            "-c",
            source,
        ]
        done = subprocess.run(
            [*command, "hold", run, str(idle), watch],
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode:
            sys.exit(f"the lock could not be taken: {done.stderr.strip()}")
        for _ in range(20):
            time.sleep(0.1)
            answer = ask({"do": "check", "run": run, "watch": watch})
            if answer and answer["mine"]:
                print(f"held by {answer['holder']}")
                return
        if time.monotonic() >= until:
            sys.exit(held_by(answer, wait))
        time.sleep(3)


def release(run):
    ask({"do": "release", "run": run})


if __name__ == "__main__":
    if sys.argv[1] == "take":
        take(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    elif sys.argv[1] == "release":
        release(sys.argv[2])
    else:
        hold(sys.argv[2], int(sys.argv[3]), sys.argv[4])
