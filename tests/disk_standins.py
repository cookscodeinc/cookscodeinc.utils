# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared helpers for the DANGER disk tool tests: stand-in disks, a recording lsblk/findmnt/df/wipefs, and a
pseudo-terminal runner that answers the DANGER prompt the way a person would."""

import contextlib
import json
import os
import pty
import re
import select
import shutil
import socket
import stat
import subprocess
import sys
import termios
import time
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import yaml

ROOT = Path(__file__).resolve().parents[1]
# The tests' interpreter: the account running them is "root" for the files the roles create (owner root).
AS_ROOT = ROOT / "tests/data/bin/python-as-root"
# Its python3 is the tests' own, and so the one of the Ansible that runs here.
PATH = f"{Path(sys.executable).parent}:{os.environ['PATH']}"
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"
if not PLAYBOOK.exists():
    PLAYBOOK = Path(shutil.which("ansible-playbook") or "ansible-playbook")

SUDO = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -u|-p) shift 2;; -*) shift;; *) break;; esac
done
exec "$@"
"""
# Disks are described in $FAKE_DISKS (JSON): {real path: {TYPE, SIZE, SERIAL, MODEL, tree: [{NAME, TYPE, MOUNTPOINTS}]}}
LSBLK = f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
open(os.environ["FAKE_LOG"], "a").write("lsblk " + " ".join(args) + "\\n")
disks = json.load(open(os.environ["FAKE_DISKS"]))
dev, col = args[-1], args[args.index("--output") + 1]
d = disks.get(dev)
if d is None:
    sys.exit(32)
if "--nodeps" in args:
    print(d.get(col, ""))
else:
    for node in d["tree"]:
        print(node.get(col, ""))
"""
FINDMNT = """#!/bin/sh
echo "$FAKE_DEST_SOURCE"
"""
DF = """#!/bin/sh
echo "1B-blocks Avail"
echo "$FAKE_DF"
"""
CMP = """#!/bin/sh
echo "cmp $*" >> "$FAKE_LOG"
[ -n "$FAKE_CMP_FAIL" ] && exit 1
exec /usr/bin/cmp "$@"
"""
RECORD = """#!/bin/sh
echo "$(basename "$0") $*" >> "$FAKE_LOG"
"""


@contextlib.contextmanager
def closed_port() -> Iterator[int]:
    """A port of this machine where nothing answers while the block runs. It is bound, so that no other program gets it,
    and nobody listens on it, so that a connection is refused."""
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        yield held.getsockname()[1]


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def make_disk(tmp: Path, name: str = "sdz", size: int = 1 << 20, serial: str = "SERIAL123",
              tree: list | None = None, dtype: str = "disk") -> tuple[str, str]:
    """A disk file tmp/dev/<name> with random content, its by-id link, and its lsblk description."""
    (tmp / "dev").mkdir(exist_ok=True)
    (tmp / "by-id").mkdir(exist_ok=True)
    real = tmp / "dev" / name
    real.write_bytes(os.urandom(size))
    link = tmp / "by-id" / f"ata-MODEL_{serial}"
    if not link.exists():
        link.symlink_to(real)
    disks_file = tmp / "disks.json"
    disks = json.loads(disks_file.read_text()) if disks_file.exists() else {}
    disks[str(real)] = {"TYPE": dtype, "SIZE": str(size), "SERIAL": serial, "MODEL": "MODEL",
                        "tree": tree if tree is not None else [{"NAME": str(real), "TYPE": dtype, "MOUNTPOINTS": ""}]}
    disks_file.write_text(json.dumps(disks))
    return str(link), str(real)


def at_a_terminal(argv: list[str], cwd: Path, env: dict, answer: str) -> tuple[int, str]:
    """Run argv on a pseudo-terminal and type answer once the DANGER prompt is open, like a person would."""
    pid, fd = pty.fork()
    if pid == 0:  # child
        os.chdir(cwd)
        os.execvpe(argv[0], argv, env)
    out, heard, typed, answered = b"", time.monotonic(), 0.0, False
    while True:
        asked = not answered and b"press Enter" in out
        ready, _, _ = select.select([fd], [], [], 0.02 if asked else 120)
        if ready:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            out, heard = out + chunk, time.monotonic()
        elif time.monotonic() - heard >= 120:
            os.kill(pid, 9)
            break
        if asked:
            # Ansible reads key by key while its prompt is open, and throws away what was typed before. An answer that
            # was thrown away is typed again: the prompt is still open then.
            with contextlib.suppress(termios.error):
                prompt_open = not termios.tcgetattr(fd)[3] & termios.ICANON
                if prompt_open and time.monotonic() - typed > 1:
                    os.write(fd, answer.encode() + b"\r")
                    typed = time.monotonic()
                answered = typed > 0 and not prompt_open
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status), out.decode(errors="replace").replace("\r\n", "\n")


def stand_ins(tmp: Path, env_extra: dict | None = None) -> dict[str, str]:
    """The stand-in programs and the disks of the machine in tmp; what its programs find in their environment."""
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    for name, text in (("sudo", SUDO), ("lsblk", LSBLK), ("findmnt", FINDMNT), ("df", DF), ("cmp", CMP),
                       ("wipefs", RECORD)):
        executable(bindir / name, text)
    if not (tmp / "disks.json").exists():
        (tmp / "disks.json").write_text("{}")
    (tmp / "log").write_text("")
    return {"PATH": f"{bindir}:{PATH}", "FAKE_LOG": str(tmp / "log"),
            "FAKE_DISKS": str(tmp / "disks.json"), "FAKE_DEST_SOURCE": "/dev/sdb1", "FAKE_DF": f"{1 << 40} {1 << 39}",
            **(env_extra or {})}


def play_book(tmp: Path, plays: list, env: dict, *options: str, answer: str | None = None) -> tuple[int, str]:
    """Run plays with the roles of this collection, with a person at the terminal (answer) or without a terminal."""
    (tmp / "play.yml").write_text(yaml.safe_dump(plays))
    whole = {**os.environ, "ANSIBLE_ROLES_PATH": str(ROOT / "roles"), "ANSIBLE_BECOME_EXE": str(tmp / "bin/sudo"),
             "ANSIBLE_LOCALHOST_WARNING": "False", "ANSIBLE_NOCOLOR": "1", "ANSIBLE_PIPELINING": "True", **env}
    argv = [str(PLAYBOOK), "-c", "local", "-e", json.dumps({"ansible_python_interpreter": str(AS_ROOT)}), *options,
            str(tmp / "play.yml")]
    if answer is not None:
        return at_a_terminal(argv, tmp, whole, answer)
    result = subprocess.run(argv, cwd=tmp, env=whole, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            check=False)
    return result.returncode, result.stdout + result.stderr


def run(tmp: Path, role: str, tasks_from: str, variables: dict, *, answer: str | None = None,
        env_extra: dict | None = None) -> tuple[int, str, list[str]]:
    env = stand_ins(tmp, env_extra)
    play = [{"hosts": "localhost", "gather_facts": False,
             "tasks": [{"ansible.builtin.include_role": {"name": role, "tasks_from": tasks_from}}]}]
    rc, out = play_book(tmp, play, env, "-i", "localhost,", "-e", yaml.safe_dump(variables, default_flow_style=True).strip(),
                        answer=answer)
    return rc, out, (tmp / "log").read_text().splitlines()


class Machine(NamedTuple):
    """One of several machines in one run of Ansible: its folder and variables, and what its programs find in their
    environment."""

    folder: Path
    variables: dict
    env: dict


class Outcome(NamedTuple):
    """What one of several machines in one run did. "rc" is 0 when nothing failed on it, "changed" the number of tasks that
    changed something; "out" is what Ansible said about this machine, "everything" all it said in that run, for what must
    not be said at all."""

    folder: Path
    rc: int
    changed: int
    out: str
    everything: str

    @property
    def log(self) -> list[str]:
        return (self.folder / "log").read_text().splitlines()


def side_by_side(top: Path, play: dict, machines: dict[str, Machine], *, answer: str | None = None,
                 env: dict | None = None) -> dict[str, Outcome]:
    """One run of a play on several machines at once, for cases that need nothing from each other: each has its own
    folder, variables and stand-ins, and one that fails does not stop the others."""
    hosts = {name: {**machine.variables, "stand_in_environment": machine.env} for name, machine in machines.items()}
    (top / "inventory.json").write_text(json.dumps({"all": {"hosts": hosts}}))
    plays = [{"hosts": "all", "gather_facts": False, "environment": "{{ stand_in_environment }}", **play}]
    (top / "bin").mkdir()
    executable(top / "bin/sudo", SUDO)
    _, said = play_book(top, plays, env or {}, "-i", str(top / "inventory.json"), answer=answer)
    # What Ansible says about one machine starts with "fatal: [its name]: " or another word for the result, and ends where
    # the next result, an "[ERROR]" that names no machine, or an empty line starts.
    parts = [(re.match(r"\w+: \[([^]]+)\]", part), part) for part in re.split(r"\n(?=\w+: \[|\[|\n)", said)]
    recap = {name: (int(failed), int(changed)) for name, changed, failed in
             re.findall(r"^(\S+) +: ok=\d+ +changed=(\d+) .*failed=(\d+)", said, re.MULTILINE)}
    assert set(recap) == set(machines), said
    return {
        name: Outcome(machine.folder, *recap[name], "\n".join(p for about, p in parts if about and about[1] == name), said)
        for name, machine in machines.items()
    }
