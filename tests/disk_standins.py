# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared helpers for the DANGER disk tool tests: stand-in disks, a recording lsblk/findmnt/df/wipefs, and a
pseudo-terminal runner that answers the DANGER prompt the way a person would."""

import json
import os
import pty
import select
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
# The tests' interpreter: the account running them is "root" for the files the roles create (owner root).
AS_ROOT = ROOT / "tests/data/bin/python-as-root"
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
    """Run argv on a pseudo-terminal and type answer once the DANGER prompt appears, like a person would."""
    pid, fd = pty.fork()
    if pid == 0:  # child
        os.chdir(cwd)
        os.execvpe(argv[0], argv, env)
    out, typed = b"", False
    while True:
        ready, _, _ = select.select([fd], [], [], 120)
        if not ready:
            os.kill(pid, 9)
            break
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            break
        if not chunk:
            break
        out += chunk
        if not typed and b"press Enter" in out:
            # Ansible clears typed-ahead input when the prompt opens; type after it is ready, as a person would.
            time.sleep(1.5)
            os.write(fd, answer.encode() + b"\r")
            typed = True
    _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status), out.decode(errors="replace").replace("\r\n", "\n")


def run(tmp: Path, role: str, tasks_from: str, variables: dict, *, answer: str | None = None,
        env_extra: dict | None = None) -> tuple[int, str, list[str]]:
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    for name, text in (("sudo", SUDO), ("lsblk", LSBLK), ("findmnt", FINDMNT), ("df", DF), ("cmp", CMP),
                       ("wipefs", RECORD)):
        executable(bindir / name, text)
    if not (tmp / "disks.json").exists():
        (tmp / "disks.json").write_text("{}")
    log = tmp / "log"
    log.write_text("")
    play = [{"hosts": "localhost", "gather_facts": False,
             "tasks": [{"ansible.builtin.include_role": {"name": role, "tasks_from": tasks_from}}]}]
    (tmp / "play.yml").write_text(yaml.safe_dump(play))
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "ANSIBLE_ROLES_PATH": str(ROOT / "roles"),
           "ANSIBLE_BECOME_EXE": str(bindir / "sudo"), "ANSIBLE_LOCALHOST_WARNING": "False", "ANSIBLE_NOCOLOR": "1",
           "FAKE_LOG": str(log), "FAKE_DISKS": str(tmp / "disks.json"), "FAKE_DEST_SOURCE": "/dev/sdb1",
           "FAKE_DF": f"{1 << 40} {1 << 39}", **(env_extra or {})}
    argv = [str(PLAYBOOK), "-i", "localhost,", "-c", "local", "-e", "ansible_python_interpreter=" + str(AS_ROOT),
            "-e", yaml.safe_dump(variables, default_flow_style=True).strip(), str(tmp / "play.yml")]
    if answer is not None:
        rc, out = at_a_terminal(argv, tmp, env, answer)
        return rc, out, log.read_text().splitlines()
    result = subprocess.run(argv, cwd=tmp, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            check=False)
    return result.returncode, result.stdout + result.stderr, log.read_text().splitlines()
