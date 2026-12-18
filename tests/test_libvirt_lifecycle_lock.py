# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Test the actual Linux flock verification without privileged fixture access."""

import fcntl
import subprocess
import sys
from pathlib import Path

import pytest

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
