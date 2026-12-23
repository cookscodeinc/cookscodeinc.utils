# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Test the actual Linux flock verification without privileged fixture access."""

import fcntl
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from libvirt_standins import Host

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "roles/libvirt_network/files/lifecycle_lock.py"
)
VERIFY = """
import os
import runpy
import sys
from pathlib import Path

verify = runpy.run_path(sys.argv[1])["verify_lock"]
try:
    verify(Path(sys.argv[2]), Path("/proc"), os.getuid(), os.getppid())
except (ValueError, OSError) as error:
    raise SystemExit(str(error)) from None
"""


@pytest.fixture
def lock_path(tmp_path):
    directory = tmp_path / "control"
    directory.mkdir(mode=0o700)
    lock = directory / "host.lock"
    lock.touch(mode=0o600)
    return lock


def verify(path):
    return subprocess.run(
        [sys.executable, "-B", "-c", VERIFY, str(SCRIPT), str(path)],
        check=False,
        capture_output=True,
        text=True,
    )


def test_actual_exclusive_lock_is_visible_in_descendant(lock_path):
    with lock_path.open("rb") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = verify(lock_path)
        assert result.returncode == 0, result.stderr


def test_unlocked_and_shared_lock_do_not_qualify(lock_path):
    result = verify(lock_path)
    assert "Exclusive host lifecycle lock is not held" in result.stderr
    with lock_path.open("rb") as holder:
        fcntl.flock(holder, fcntl.LOCK_SH | fcntl.LOCK_NB)
        result = verify(lock_path)
        assert "Exclusive host lifecycle lock is not held" in result.stderr


def test_nonancestor_kernel_lock_is_refused(lock_path):
    with subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-c",
            """import fcntl, sys
with open(sys.argv[1], 'rb') as file:
    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    print('held', flush=True)
    sys.stdin.readline()
""",
            str(lock_path),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as other:
        assert other.stdout.readline().strip() == "held"
        try:
            result = verify(lock_path)
            assert "not held by this transaction" in result.stderr
            with lock_path.open("rb") as competing, pytest.raises(BlockingIOError):
                fcntl.flock(competing, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            other.stdin.write("\n")
            other.stdin.flush()


def test_denies_symlink_and_permissive_lock_directory(lock_path):
    link = lock_path.with_name("other.lock")
    link.symlink_to(lock_path)
    assert verify(link).returncode != 0
    lock_path.parent.chmod(0o755)
    result = verify(lock_path)
    assert "Untrusted lifecycle lock directory" in result.stderr


def fake_status(proc, pid, ppid, uid=1000):
    (proc / str(pid)).mkdir()
    (proc / str(pid) / "status").write_text(
        f"Name:\tx\nPPid:\t{ppid}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n", encoding="ascii"
    )


def test_ancestry_stops_at_namespace_boundary(tmp_path):
    ancestry = __import__("runpy").run_path(str(SCRIPT))["ancestry"]
    fake_status(tmp_path, 40, 7)
    fake_status(tmp_path, 7, 0)
    assert [pid for pid, _ in ancestry(40, tmp_path)] == [40, 7]


def test_ancestry_loop_is_refused(tmp_path):
    ancestry = __import__("runpy").run_path(str(SCRIPT))["ancestry"]
    fake_status(tmp_path, 40, 7)
    fake_status(tmp_path, 7, 40)
    with pytest.raises(ValueError, match="Unexpected process ancestry"):
        list(ancestry(40, tmp_path))


ENTRY = [
    {
        "hosts": "all",
        "gather_facts": False,
        "tasks": [
            {
                "ansible.builtin.include_role": {
                    "name": "cookscodeinc.utils.libvirt_network",
                    "tasks_from": "lifecycle_lock",
                }
            },
            {"ansible.builtin.debug": {"msg": "the caller goes on"}},
        ],
    }
]


@pytest.mark.parametrize(
    ("hold", "options", "goes_on"),
    [(True, (), True), (False, (), False), (False, ("--check",), True)],
    ids=["held", "not held", "check mode needs no lock"],
)
def test_the_entry_point_lets_a_caller_go_on_only_with_the_lock(tmp_path, hold, options, goes_on):
    """Real Ansible runs the real entry point; only the lock's place and its owner are the test's (libvirt_standins)."""
    host = Host(tmp_path)
    before = host.snapshot()
    done = host.ansible(ENTRY, *options, hold=hold)
    said = done.stdout + done.stderr
    assert (done.returncode == 0) is goes_on, said[-3000:]
    assert ("the caller goes on" in done.stdout) is goes_on, said[-3000:]
    assert ("Exclusive host lifecycle lock is not held" in said) is not goes_on, said[-3000:]
    assert host.snapshot() == before and host.get()["changes"] == []


def test_the_entry_point_has_an_argument_spec_and_a_readme_section():
    role = SCRIPT.parents[1]
    specs = yaml.safe_load((role / "meta/argument_specs.yml").read_text())["argument_specs"]
    assert specs["lifecycle_lock"]["options"] == {}
    assert 'tasks_from: "lifecycle_lock"' in (role / "README.md").read_text()
