# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""filesystem targets, run end to end against stand-ins.

The role's tasks run through ansible-playbook with blkid, wipefs, lsblk and mkfs replaced by recording scripts, on disk
files reached through a by-id style folder. Formatting erases a disk, so every refusal must run no mkfs. Never skips.
"""

import os
import pty
import select
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"
if not PLAYBOOK.exists():
    PLAYBOOK = Path(shutil.which("ansible-playbook") or "ansible-playbook")
AS_ROOT = Path(sys.executable)

SUDO = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -u|-p) shift 2;; -*) shift;; *) break;; esac
done
exec "$@"
"""
# Filesystems live in $FAKE_FS/<disk> (blkid export lines).
BLKID = """#!/bin/sh
echo "blkid $*" >> "$FAKE_LOG"
for last; do :; done
f="$FAKE_FS/$(basename "$last")"
[ -s "$f" ] || exit 2
cat "$f"
"""
WIPEFS = """#!/bin/sh
echo "wipefs $*" >> "$FAKE_LOG"
for last; do :; done
grep -E "^$(basename "$last") " "$FAKE_SIGS" 2>/dev/null | cut -d' ' -f2-
"""
LSBLK = """#!/bin/sh
echo "lsblk $*" >> "$FAKE_LOG"
for last; do :; done
n=$(basename "$last")
pick() { v=$(grep -E "^$n " "$1" 2>/dev/null | cut -d' ' -f2); echo "${v:-$2}"; }
case "$*" in
  *"--output TYPE"*) pick "$FAKE_TYPES" disk;;
  *"--output SIZE"*) pick "$FAKE_SIZES" 1000204886016;;
  *"--output MOUNTPOINTS"*) pick "$FAKE_MOUNTED" "";;
  *"--output NAME"*) echo "$n"; grep -E "^$n " "$FAKE_PARTS" 2>/dev/null | cut -d' ' -f2;;
esac
"""
MKFS = """#!/bin/sh
echo "$(basename "$0") $*" >> "$FAKE_LOG"
for last; do :; done
t=$(basename "$0" | cut -d. -f2)
label=""; prev=""
for a; do [ "$prev" = "-L" ] && label="$a"; prev="$a"; done
printf 'UUID=f00dfeed-0000-4000-8000-000000000001\\nLABEL=%s\\nTYPE=%s\\n' "$label" "$t" \\
  > "$FAKE_FS/$(basename "$(readlink -f "$last")")"
"""


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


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


def disk(tmp: Path, name: str = "sdz") -> str:
    """A disk file (tmp/dev/<name>) reached through a by-id link (tmp/by-id/ata-DISK_<name>)."""
    (tmp / "dev").mkdir(exist_ok=True)
    (tmp / "by-id").mkdir(exist_ok=True)
    (tmp / "dev" / name).write_text("")
    link = tmp / "by-id" / f"ata-DISK_{name}"
    if not link.exists():
        link.symlink_to(tmp / "dev" / name)
    return str(link)


def target(device: str, **extra: object) -> dict:
    return {"device": device, "type": "ext4", "label": "vmstore", **extra}


def run(tmp: Path, tasks_from: str, variables: dict, *, fs: dict | None = None, sigs: str = "", types: str = "",
        sizes: str = "", mounted: str = "", parts: str = "", check: bool = False,
        facts: bool = False, answer: str | None = None) -> tuple[int, str, list[str]]:
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    for name, text in (("sudo", SUDO), ("blkid", BLKID), ("wipefs", WIPEFS), ("lsblk", LSBLK),
                       ("mkfs.ext4", MKFS), ("mkfs.xfs", MKFS)):
        executable(bindir / name, text)
    (tmp / "fs").mkdir(exist_ok=True)
    for name, text in (fs or {}).items():
        (tmp / "fs" / name).write_text(text)
    for name, text in (("sigs", sigs), ("types", types), ("sizes", sizes), ("mounted", mounted), ("parts", parts)):
        (tmp / name).write_text(text)
    log = tmp / "log"
    log.write_text("")
    play = [{"hosts": "localhost", "gather_facts": facts,
             "tasks": [{"ansible.builtin.include_role": {"name": "filesystem", "tasks_from": tasks_from}}]}]
    (tmp / "play.yml").write_text(yaml.safe_dump(play))
    extra = {"filesystem_device_prefixes": [str(tmp / "by-id") + "/"], "filesystem_format_allowed": True, **variables}
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "ANSIBLE_ROLES_PATH": str(ROOT / "roles"),
           "ANSIBLE_BECOME_EXE": str(bindir / "sudo"), "ANSIBLE_LOCALHOST_WARNING": "False", "ANSIBLE_NOCOLOR": "1",
           "FAKE_LOG": str(log), "FAKE_FS": str(tmp / "fs"), "FAKE_SIGS": str(tmp / "sigs"),
           "FAKE_TYPES": str(tmp / "types"), "FAKE_SIZES": str(tmp / "sizes"), "FAKE_MOUNTED": str(tmp / "mounted"),
           "FAKE_PARTS": str(tmp / "parts")}
    argv = [str(PLAYBOOK), "-i", "localhost,", "-c", "local", "-e", "ansible_python_interpreter=" + str(AS_ROOT),
            "-e", yaml.safe_dump(extra, default_flow_style=True).strip(), str(tmp / "play.yml")]
    if check:
        argv.append("--check")
    if answer is not None:
        rc, out = at_a_terminal(argv, tmp, env, answer)
        return rc, out, log.read_text().splitlines()
    result = subprocess.run(argv, cwd=tmp, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                            check=False)
    return result.returncode, result.stdout + result.stderr, log.read_text().splitlines()


def mkfs_runs(log: list[str]) -> list[str]:
    return [line for line in log if line.startswith("mkfs.")]


def one(tmp: Path, device_target: dict, **kwargs: object) -> tuple[int, str, list[str]]:
    return run(tmp, "configure/01_target", {"filesystem_target": device_target}, **kwargs)


def confirmed(tmp: Path, device_target: dict, **kwargs: object) -> tuple[int, str, list[str]]:
    """One target, with the label typed at the DANGER pause."""
    return one(tmp, device_target, answer=device_target["label"], **kwargs)


def test_a_blank_disk_is_not_formatted_without_approval(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device))
    assert rc != 0, out
    assert "needs format_approved: true" in out
    assert mkfs_runs(log) == []


def test_an_approved_blank_disk_is_formatted_after_the_label_is_typed(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = confirmed(tmp_path, target(device, format_approved=True))
    assert rc == 0, out
    assert mkfs_runs(log) == [f"mkfs.ext4 -q -L vmstore {device}"]
    assert "DANGER" in out and "resolves:" in out and "1000204886016 bytes" in out
    assert "UUID f00dfeed-0000-4000-8000-000000000001" in out
    assert "storage_layout_filesystems" in out


@pytest.mark.parametrize("answer", ["", "yes", "y", "VMSTORE", "vmstor"])
def test_any_other_answer_formats_nothing(tmp_path: Path, answer: str) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True), answer=answer)
    assert rc != 0, out
    assert "was not confirmed" in out
    assert mkfs_runs(log) == []


def test_a_run_with_no_terminal_formats_nothing(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True))
    assert rc != 0, out
    assert "was not confirmed" in out
    assert mkfs_runs(log) == []


def test_xfs_is_made_with_mkfs_xfs(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = confirmed(tmp_path, target(device, type="xfs", format_approved=True))
    assert rc == 0, out
    assert mkfs_runs(log) == [f"mkfs.xfs -q -L vmstore {device}"]


def test_a_second_run_adopts_the_filesystem_and_changes_nothing(tmp_path: Path) -> None:
    device = disk(tmp_path)
    assert confirmed(tmp_path, target(device, format_approved=True))[0] == 0
    rc, out, log = one(tmp_path, target(device, format_approved=True))  # no terminal: adopting never pauses
    assert rc == 0, out
    assert mkfs_runs(log) == []
    assert "changed=0" in out
    assert "About to ERASE" not in out
    assert "UUID f00dfeed-0000-4000-8000-000000000001" in out


def test_an_adopted_filesystem_with_another_label_is_kept_with_a_warning(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True),
                       fs={"sdz": "UUID=1111\nLABEL=oldname\nTYPE=ext4\n"})
    assert rc == 0, out
    assert mkfs_runs(log) == []
    assert "labelled 'oldname'" in out


@pytest.mark.parametrize("found", ["UUID=2222\nTYPE=xfs\n", "UUID=a:b:c:d\nTYPE=linux_raid_member\n",
                                   "TYPE=crypto_LUKS\n", "PTTYPE=gpt\nTYPE=swap\n"])
def test_anything_else_on_the_disk_is_never_formatted_even_with_approval(tmp_path: Path, found: str) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True), fs={"sdz": found})
    assert rc != 0, out
    assert "is\nnever formatted" in out or "never formatted" in out.replace("\n", " ")
    assert mkfs_runs(log) == []


def test_a_signature_blkid_misses_still_stops_formatting(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True), sigs="sdz gpt\nsdz PMBR\n")
    assert rc != 0, out
    assert "gpt" in out
    assert mkfs_runs(log) == []


@pytest.mark.parametrize("state", [
    {"mounted": "sdz /mnt/something"},
    {"parts": "sdz sdz1\n"},
    {"types": "sdz rom"},
    {"types": "sdz loop"},
])
def test_a_mounted_partitioned_or_odd_device_is_never_formatted(tmp_path: Path, state: dict) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True), **state)
    assert rc != 0, out
    assert "not safe to format" in out
    assert mkfs_runs(log) == []


def test_the_expected_size_must_match(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True, expected_size_bytes=2000398934016))
    assert rc != 0, out
    assert "expected 2000398934016" in out
    assert mkfs_runs(log) == []
    rc, out, log = confirmed(tmp_path, target(device, format_approved=True, expected_size_bytes=1000204886016))
    assert rc == 0, out
    assert len(mkfs_runs(log)) == 1


def test_an_md_array_can_be_formatted(tmp_path: Path) -> None:
    device = disk(tmp_path, "md127")
    rc, out, log = confirmed(tmp_path, target(device, format_approved=True), types="md127 raid1")
    assert rc == 0, out
    assert len(mkfs_runs(log)) == 1


def test_a_missing_device_stops_the_run(tmp_path: Path) -> None:
    (tmp_path / "by-id").mkdir()
    rc, out, log = one(tmp_path, target(str(tmp_path / "by-id" / "ata-NOT_THERE"), format_approved=True))
    assert rc != 0, out
    assert "does not exist" in out
    assert mkfs_runs(log) == []


def test_check_mode_never_formats(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True), check=True)
    assert rc == 0, out
    assert mkfs_runs(log) == []
    assert "About to ERASE" not in out


@pytest.mark.parametrize("bad", [
    {"device": "/dev/sdb"},
    {"device": "BYID/"},
    {"device": "BYID/../sda"},
    {"type": "ntfs"},
    {"label": "label-longer-than-12"},
    {"label": ""},
    {"expected_size_bytes": 0},
])
def test_bad_settings_are_refused(tmp_path: Path, bad: dict) -> None:
    device = disk(tmp_path)
    item = target(device, format_approved=True)
    item.update({k: (v.replace("BYID", str(tmp_path / "by-id")) if isinstance(v, str) else v) for k, v in bad.items()})
    rc, out, log = run(tmp_path, "configure/00_validate", {"filesystem_targets": [item]})
    assert rc != 0, out
    assert mkfs_runs(log) == []


def test_a_device_or_label_listed_twice_is_refused(tmp_path: Path) -> None:
    a, b = disk(tmp_path, "sdy"), disk(tmp_path, "sdz")
    for targets in ([target(a), target(a, label="other")], [target(a), target(b)]):
        rc, out, _ = run(tmp_path, "configure/00_validate", {"filesystem_targets": targets})
        assert rc != 0, out
        assert "only once" in out


def test_good_settings_pass(tmp_path: Path) -> None:
    a, b = disk(tmp_path, "sdy"), disk(tmp_path, "sdz")
    rc, out, _ = run(tmp_path, "configure/00_validate",
                     {"filesystem_targets": [target(a), target(b, type="xfs", label="data_2", expected_size_bytes=5)]})
    assert rc == 0, out


@pytest.mark.parametrize("state", ["absent", "teardown"])
def test_absent_and_teardown_touch_no_device(tmp_path: Path, state: str) -> None:
    device = disk(tmp_path)
    rc, out, log = run(tmp_path, "main", {"filesystem_state": state, "filesystem_targets": [target(device)]},
                       fs={"sdz": "UUID=1\nTYPE=ext4\nLABEL=vmstore\n"}, facts=True)
    assert rc == 0, out
    # Fact gathering runs its own lsblk and blkid; the role itself reads and writes no device.
    assert [line for line in log if "--probe" in line or line.startswith(("wipefs", "mkfs."))] == []
    assert "no filesystem is erased" in out


def test_a_play_that_does_not_allow_formatting_only_warns(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = run(tmp_path, "configure/01_target",
                       {"filesystem_target": target(device, format_approved=True), "filesystem_format_allowed": False})
    assert rc == 0, out
    assert "is blank. This play does not format" in out
    assert "About to ERASE" not in out
    assert mkfs_runs(log) == []


def test_the_default_play_never_formats() -> None:
    defaults = yaml.safe_load((ROOT / "roles/filesystem/defaults/main.yml").read_text())
    assert defaults["filesystem_format_allowed"] is False
