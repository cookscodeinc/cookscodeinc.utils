# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""roles/libvirt_network/files/run_lock.py with real processes and a real flock: a run holds the lock, or loses it.

Only systemd-run is a stand-in (it starts the holder in the background), and the lock's folder and "root" are this test's.
A run of Ansible is a small program of that name that runs what it is told, so it can die like one.
"""

import json
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

FILES = Path(__file__).resolve().parents[1] / "roles/libvirt_network/files"
SESSION = "/user.slice/user-1000.slice/session-9.scope"
ANSIBLE = """
import json, subprocess, sys
for line in sys.stdin:
    done = subprocess.run(json.loads(line), capture_output=True, text=True)
    print(json.dumps([done.returncode, done.stdout, done.stderr]), flush=True)
"""


class Run:
    """A run of Ansible on the host itself."""

    def __init__(
        self, place: Path, name: str, program: str = "ansible-playbook"
    ) -> None:
        self.place, self.name = place, name
        env = dict(os.environ, PATH=f"{place / 'bin'}:{os.environ['PATH']}")
        argv = [sys.executable, str(place / program)]
        self.process = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env
        )

    def do(self, program: str, *args: str) -> tuple[int, str]:
        source = (self.place / program).read_text(encoding="utf-8")
        self.process.stdin.write(
            json.dumps(["/usr/bin/python3", "-I", "-B", "-c", source, *args]) + "\n"
        )
        self.process.stdin.flush()
        code, out, err = json.loads(self.process.stdout.readline())
        return code, out + err

    def take(self, wait: int = 0, idle: int = 2) -> tuple[int, str]:
        return self.do("run_lock.py", "take", self.name, str(wait), str(idle))

    def check(self) -> tuple[int, str]:
        return self.do("lifecycle_lock.py", self.name)

    def die(self) -> None:
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


@pytest.fixture
def place(tmp_path: Path):
    # The path of a socket has at most 107 characters, and pytest's own folders are long.
    folder = Path(f"/tmp/run-lock-{os.getpid()}-{time.monotonic_ns()}")
    folder.mkdir(mode=0o700)
    (tmp_path / "bin").mkdir()
    started = tmp_path / "started"
    starter = f'#!/bin/bash\nprintf "%s\\n" "$@" > "{tmp_path}/asked"\n'
    starter += 'while [ "$1" != "--" ]; do shift; done; shift\nsetsid "$@" > /dev/null 2>&1 < /dev/null &\n'
    (tmp_path / "bin/systemd-run").write_text(
        starter + f'echo $! >> "{started}"\n', encoding="utf-8"
    )
    (tmp_path / "bin/systemd-run").chmod(0o755)
    # "over-ssh" stands for what sshd starts: no Ansible is above it on this host.
    for name in ("ansible-playbook", "over-ssh"):
        (tmp_path / name).write_text(ANSIBLE, encoding="utf-8")
    # Everything here happens in one SSH session, with the shell of somebody who stays.
    (tmp_path / "cgroup").write_text(f"0::{SESSION}\n", encoding="ascii")
    scope = tmp_path / "groups" / SESSION.lstrip("/")
    scope.mkdir(parents=True)
    shutil.copy(shutil.which("sleep"), tmp_path / "sshd")
    daemon = subprocess.Popen([str(tmp_path / "sshd"), "300"])
    shell = subprocess.Popen(["sleep", "300"])
    procs = scope / "cgroup.procs"
    procs.write_text(f"{daemon.pid}\n{shell.pid}\n", encoding="ascii")
    real = "/run/cookscodeinc-libvirt-lifecycle"
    for name, changes in {
        "run_lock.py": {
            "OWNER = 0": f"OWNER = {os.getuid()}",
            'Path("/sys/fs/cgroup")': f'Path("{tmp_path}/groups")',
            'Path("/proc/self/cgroup")': f'Path("{tmp_path}/cgroup")',
        },
        "lifecycle_lock.py": {
            '(proc / "self/cgroup")': f'Path("{tmp_path}/cgroup")',
            "os.geteuid() == 0": "True",
            'Path("/proc"), 0,': f'Path("/proc"), {os.getuid()},',
        },
    }.items():
        text = (FILES / name).read_text(encoding="utf-8")
        for old, new in {real: str(folder), **changes}.items():
            assert old in text, old
            text = text.replace(old, new)
        (tmp_path / name).write_text(text, encoding="utf-8")
    runs: list[Run] = []

    def start(name: str, program: str = "ansible-playbook") -> Run:
        runs.append(Run(tmp_path, name, program))
        return runs[-1]

    start.folder, start.started = folder, started
    start.procs, start.daemon, start.shell = procs, daemon, shell
    yield start
    for run in runs:
        run.die()
    for process in (daemon, shell):
        process.kill()
        process.wait()
    for number in (
        started.read_text(encoding="utf-8").split() if started.exists() else []
    ):
        try:
            os.kill(int(number), signal.SIGKILL)
        except ProcessLookupError:
            pass
    shutil.rmtree(folder)


def test_a_run_holds_the_lock_between_its_tasks_and_gives_it_back(place) -> None:
    one, two = place("one"), place("two")
    code, said = one.take()
    assert code == 0, said
    for _ in range(3):
        time.sleep(1)
        assert one.check() == (0, "")
    code, said = two.check()
    assert code == 1 and "does not hold the host lifecycle lock any more" in said
    code, said = two.take()
    assert code == 1 and "another run has held this host's libvirt lock" in said
    assert "That run is still at work" in said and "sudo systemctl stop" in said
    # Another run cannot give it back either.
    two.do("run_lock.py", "release", "two")
    assert one.check()[0] == 0
    assert one.do("run_lock.py", "release", "one")[0] == 0
    assert two.take(wait=5)[0] == 0
    code, said = one.check()
    assert code == 1 and "any more" in said


def test_a_run_that_works_long_on_the_same_host_keeps_it(place) -> None:
    one = place("one")
    assert one.take(idle=1)[0] == 0
    time.sleep(4)
    assert one.check()[0] == 0


def test_a_dead_runs_lock_is_given_up_and_never_comes_back_to_it(place) -> None:
    one, two = place("one"), place("two")
    assert one.take(idle=3)[0] == 0
    one.die()
    assert (
        two.take()[0] == 1
    )  # not at once: a command of the dead run may still be at work
    code, said = two.take(wait=20)
    assert code == 0, said
    late = place("one")
    assert late.check()[0] == 1


def test_a_dead_runs_lock_is_given_up_although_the_shell_it_was_typed_in_lives_on(
    place,
) -> None:
    """The run has asked for its lock from inside the session, as every role does before it changes something."""
    one, two = place("one"), place("two")
    assert one.take(idle=3)[0] == 0
    assert one.check()[0] == 0
    one.die()
    # He types the next command there, which is no command of the dead run.
    later = subprocess.Popen(["sleep", "60"])
    try:
        with place.procs.open("a", encoding="ascii") as session:
            session.write(f"{later.pid}\n")
        code, said = two.take(wait=20)
        assert code == 0, said
    finally:
        later.kill()
        later.wait()


def test_a_dead_run_that_nobody_buried_is_dead(place) -> None:
    one, two = place("one"), place("two")
    assert one.take(idle=3)[0] == 0
    one.process.kill()  # and no wait(): it stays in the list of processes
    code, said = two.take(wait=20)
    assert code == 0, said


def test_over_ssh_a_command_keeps_the_lock_and_what_was_left_behind_does_not(
    place,
) -> None:
    one, two = place("one", "over-ssh"), place("two", "over-ssh")
    assert one.take(idle=3)[0] == 0
    command = subprocess.Popen(["sleep", "60"])
    session = place.procs.read_text(encoding="ascii")
    try:
        place.procs.write_text(f"{session}{command.pid}\n", encoding="ascii")
        time.sleep(5)  # longer than idle, and without another task
        assert one.check()[0] == 0
        time.sleep(5)
        code, said = two.take()
        assert code == 1 and "still at work" in said
        # Ansible was killed and its connection ended. What it had started stays.
        place.procs.write_text(f"{place.shell.pid}\n{command.pid}\n", encoding="ascii")
        code, said = two.take(wait=20)
        assert code == 0, said
    finally:
        command.kill()
        command.wait()


def test_who_waits_in_vain_is_told_which_lock_it_is_and_what_to_do(place) -> None:
    one, two = place("one"), place("two")
    assert one.take(idle=60)[0] == 0
    one.die()
    time.sleep(7)
    code, said = two.take()
    assert code == 1 and "60 seconds after it the lock is given back by itself" in said
    unit = re.search(r"as the unit (\S+)\. That run gave its last sign", said)
    assert unit and f"sudo systemctl stop {unit.group(1)}" in said


def test_a_holder_that_was_killed_is_no_holder(place) -> None:
    one = place("one")
    code, said = one.take()
    assert code == 0, said
    os.kill(int(re.search(r"held by (\d+)", said).group(1)), signal.SIGKILL)
    time.sleep(0.5)
    code, said = one.check()
    assert code == 1 and "any more" in said


def test_the_check_of_before_does_not_take_the_runs_holder_for_its_own(place) -> None:
    """Without the number only an ancestor counts, as before."""
    one = place("one")
    assert one.take()[0] == 0
    code, said = one.do("lifecycle_lock.py", "")
    assert code == 1 and "not held by this transaction" in said


def test_an_ssh_session_is_alive_while_something_but_sshd_runs_in_it(
    tmp_path: Path,
) -> None:
    program = runpy.run_path(str(FILES / "run_lock.py"))
    at_work = program["at_work"]
    at_work.__globals__["CGROUPS"] = tmp_path
    scope = tmp_path / "user.slice/session-7.scope"
    scope.mkdir(parents=True)
    shutil.copy(shutil.which("sleep"), tmp_path / "sshd")
    daemon = subprocess.Popen([str(tmp_path / "sshd"), "60"])
    command = subprocess.Popen(["sleep", "60"])
    try:
        time.sleep(0.2)
        procs, watch = scope / "cgroup.procs", "scope:/user.slice/session-7.scope"
        procs.write_text(f"{daemon.pid}\n", encoding="utf-8")
        assert at_work(watch) is False
        procs.write_text(f"{daemon.pid}\n{command.pid}\n", encoding="utf-8")
        assert at_work(watch) is True
        # Without the connection nobody is at work, and what is older than the lock is not the run's.
        assert at_work(watch, int(program["started"](command.pid)) + 1) is False
        procs.write_text(f"{command.pid}\n", encoding="utf-8")
        assert at_work(watch) is False
        assert at_work("scope:/user.slice/session-8.scope") is False
        start = program["started"](command.pid)
        assert at_work(f"pid:{command.pid}:{start}") is True
        assert (
            at_work(f"pid:{command.pid}:{int(start) + 1}") is False
        )  # the number belongs to another process now
    finally:
        for process in (daemon, command):
            process.kill()
            process.wait()


def test_the_unit_says_what_it_is(place, tmp_path: Path) -> None:
    """systemctl list-units would show the whole program otherwise."""
    run = place("one")
    assert run.take()[0] == 0
    asked = (tmp_path / "asked").read_text(encoding="utf-8").splitlines()
    (said,) = [line for line in asked if line.startswith("--description=")]
    assert (
        said
        == f"--description=The host's libvirt lock, held for the run {run.name[:8]} of Ansible"
    )
    assert asked.index(said) < asked.index("--")
