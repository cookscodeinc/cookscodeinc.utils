# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""storage_layout runs end to end against stand-ins: findmnt, df, fuser and sudo are scripts, and ansible.posix.mount
is a recording module, so every decision of the role is exercised without touching the machine's mounts.

Every refusal must change nothing: no mount call, no fstab change. (decided: "This is not something that we
can afford for it to fail on any part of the run".)
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"

FINDMNT = """#!/bin/sh
# findmnt --noheadings --output COLS --mountpoint PATH: answers from $FAKE_MOUNTS (lines "PATH FSROOT").
for last; do :; done
line=$(grep -E "^$last " "$FAKE_MOUNTS" 2>/dev/null | tail -n 1)
[ -n "$line" ] || exit 1
case "$*" in *TARGET,FSROOT*|*TARGET,UUID*) echo "$line";; *) echo "${line%% *}";; esac
"""
DF = """#!/bin/sh
for last; do :; done
case "$*" in *size,avail*)
  echo "1B-blocks Avail"; cat "$FAKE_SPACE" 2>/dev/null || echo "1000000000000 900000000000"; exit 0;;
esac
echo "Use% Mounted on"
pcent=$(grep -E "^$last " "$FAKE_DF" | cut -d' ' -f2)
echo "${pcent:-10%} $last"
"""
FUSER = """#!/bin/sh
for last; do :; done
grep -qx "$last" "$FAKE_BUSY" 2>/dev/null && { echo " 1234"; exit 0; }
exit 1
"""
LSOF = """#!/bin/sh
# lsof -t +D PATH: prints a pid when PATH is listed in $FAKE_LSOF (exit 1 and no output otherwise, as lsof does).
for last; do :; done
grep -qx "$last" "$FAKE_LSOF" 2>/dev/null && { echo 4321; exit 0; }
exit 1
"""
BLKID = """#!/bin/sh
# Answers from $FAKE_BLKID (lines "UUID DEVICE TYPE"): blkid --uuid U prints DEVICE; blkid ... TYPE DEVICE prints TYPE.
for last; do :; done
case "$1" in
  --uuid) line=$(grep -E "^$last " "$FAKE_BLKID" 2>/dev/null); [ -n "$line" ] || exit 2; echo "$line" | cut -d' ' -f2;;
  *) line=$(grep -E " $last " "$FAKE_BLKID" 2>/dev/null); [ -n "$line" ] || exit 2; echo "$line" | cut -d' ' -f3;;
esac
"""
# Used where the machine has no rsync (the CI image), or with STORAGE_LAYOUT_TEST_RSYNC_STANDIN=1: the same two
# calls the role makes, done in Python.
#   rsync -aHAX --sparse --numeric-ids SRC/ DST/     -> copy (hard links, sparse files and modes kept)
#   rsync -aHAXn --checksum --delete ... SRC/ DST/   -> print every difference (nothing when identical)
RSYNC_STANDIN = """#!/usr/bin/env python3
import filecmp, os, shutil, sys
args = sys.argv[1:]
src, dst = args[-2].rstrip("/"), args[-1].rstrip("/")
if any(a.startswith("-") and "n" in a.lstrip("-") and not a.startswith("--") for a in args):
    for base, _, files in os.walk(src):
        for name in files:
            rel = os.path.relpath(os.path.join(base, name), src)
            other = os.path.join(dst, rel)
            if not os.path.exists(other) or not filecmp.cmp(os.path.join(base, name), other, shallow=False):
                print(">f " + rel)
    for base, _, files in os.walk(dst):
        for name in files:
            rel = os.path.relpath(os.path.join(base, name), dst)
            if not os.path.exists(os.path.join(src, rel)):
                print("*deleting " + rel)
    sys.exit(0)
seen = {}
for base, dirs, files in os.walk(src):
    target = os.path.join(dst, os.path.relpath(base, src))
    os.makedirs(target, exist_ok=True)
    shutil.copystat(base, target)
    for name in files:
        path, out = os.path.join(base, name), os.path.join(target, name)
        st = os.stat(path)
        if (st.st_dev, st.st_ino) in seen:
            os.link(seen[(st.st_dev, st.st_ino)], out)
            continue
        with open(path, "rb") as fin, open(out, "wb") as fout:
            while True:
                block = fin.read(65536)
                if not block:
                    break
                if block.count(0) == len(block):
                    fout.seek(len(block), 1)
                else:
                    fout.write(block)
            fout.truncate()
        shutil.copystat(path, out)
        seen[(st.st_dev, st.st_ino)] = out
"""
SUDO = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -u|-p) shift 2;; -*) shift;; *) break;; esac
done
exec "$@"
"""
MOUNT_MODULE = '''#!/usr/bin/python
import json, os
from ansible.module_utils.basic import AnsibleModule
spec = {k: {"type": "str"} for k in ("path", "src", "fstype", "opts", "dump", "passno", "state")}
module = AnsibleModule(argument_spec=spec)
with open(os.environ["FAKE_MOUNT_LOG"], "a") as fh:
    fh.write(json.dumps({k: v for k, v in module.params.items() if v is not None}) + "\\n")
module.exit_json(changed=True)
'''


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def run(tmp: Path, variables: dict[str, Any], mounts: str = "", df: str = "", busy: str = "",
        lsof: str = "", blkid: str = "", space: str = "") -> tuple[int, str, list]:
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    for name, text in (("findmnt", FINDMNT), ("df", DF), ("fuser", FUSER), ("sudo", SUDO), ("lsof", LSOF),
                       ("blkid", BLKID)):
        executable(bindir / name, text)
    if shutil.which("rsync") is None or os.environ.get("STORAGE_LAYOUT_TEST_RSYNC_STANDIN") == "1":
        executable(bindir / "rsync", RSYNC_STANDIN)
    modules = tmp / "coll/ansible_collections/ansible/posix/plugins/modules"
    modules.mkdir(parents=True, exist_ok=True)
    (modules / "mount.py").write_text(MOUNT_MODULE)
    (tmp / "coll/ansible_collections/ansible/posix/galaxy.yml").write_text(
        "namespace: ansible\nname: posix\nversion: 9.9.9\nreadme: README.md\nauthors: [test]\n"
    )
    (tmp / "mounts").write_text(mounts)
    (tmp / "df").write_text(df)
    (tmp / "busy").write_text(busy)
    (tmp / "lsof").write_text(lsof)
    (tmp / "blkid").write_text(blkid)
    if space:
        (tmp / "space").write_text(space)
    log = tmp / "mount.log"
    log.write_text("")
    play = [
        {
            "hosts": "localhost",
            "gather_facts": True,
            "vars": variables,
            "tasks": [{"ansible.builtin.include_role": {"name": "storage_layout"}}],
        }
    ]
    (tmp / "play.yml").write_text(yaml.safe_dump(play))
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "ANSIBLE_ROLES_PATH": str(ROOT / "roles"),
        "ANSIBLE_COLLECTIONS_PATH": str(tmp / "coll"),
        "ANSIBLE_BECOME_EXE": str(bindir / "sudo"),
        "ANSIBLE_LOCALHOST_WARNING": "False",
        "ANSIBLE_NOCOLOR": "1",
        "FAKE_MOUNTS": str(tmp / "mounts"),
        "FAKE_DF": str(tmp / "df"),
        "FAKE_BUSY": str(tmp / "busy"),
        "FAKE_LSOF": str(tmp / "lsof"),
        "FAKE_BLKID": str(tmp / "blkid"),
        "FAKE_SPACE": str(tmp / "space"),
        "FAKE_MOUNT_LOG": str(log),
    }
    result = subprocess.run(
        [str(PLAYBOOK), "-i", "localhost,", "-c", "local", "-e", "ansible_python_interpreter=" + sys.executable,
         "-e", '{"storage_layout_pkg_names": []}',  # no package install in the test (extra vars beat role vars)
         str(tmp / "play.yml")],
        cwd=tmp, env=env, capture_output=True, text=True, check=False,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines() if line]
    return result.returncode, result.stdout + result.stderr, calls


def layout(tmp: Path, **extra: Any) -> dict[str, Any]:
    backing = tmp / "storage"
    return {"path": str(tmp / "opt"), "source": str(backing / "opt"), "backing": str(backing), **extra}


def test_empty_path_is_bind_mounted_with_its_fstab_line(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code == 0, out
    assert calls == [{
        "path": entry["path"], "src": entry["source"], "fstype": "none", "dump": "0", "passno": "0",
        "opts": f"bind,x-systemd.requires={entry['backing']}", "state": "mounted",
    }]
    assert Path(entry["source"]).is_dir()


def test_an_existing_matching_bind_mount_only_keeps_its_fstab_line(tmp_path: Path) -> None:
    """The owner's hand-made /home line is adopted: no remount, only the fstab line kept."""
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /opt\n"
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=mounts)
    assert code == 0, out
    assert [c["state"] for c in calls] == ["present"]


def test_a_path_with_data_stops_with_the_procedure_and_changes_nothing(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt" / "app.db").write_text("data")
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code != 0
    assert calls == []
    assert "move: true" in out and ".premove" in out and "Nothing was changed" in out
    assert (tmp_path / "opt" / "app.db").read_text() == "data"


def test_over_existing_mounts_over_data_on_purpose(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt" / "old").write_text("kept underneath")
    entry = layout(tmp_path, over_existing=True)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code == 0, out
    assert [c["state"] for c in calls] == ["mounted"]


def test_a_backing_disk_that_is_not_mounted_stops_the_run(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts="")
    assert code != 0 and calls == []
    assert "is not a mounted filesystem" in out
    assert not Path(entry["source"]).exists(), "nothing may be created on the disk below an unmounted backing"


def test_a_path_mounted_from_elsewhere_stops_the_run(tmp_path: Path) -> None:
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /somewhere-else\n"
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=mounts)
    assert code != 0 and calls == []
    assert "not a bind" in out


@pytest.mark.parametrize(
    "bad",
    [
        {"path": "/", "source": "/storage/root", "backing": "/storage"},
        {"path": "/etc", "source": "/storage/etc", "backing": "/storage"},
        {"path": "/opt/", "source": "/storage/opt", "backing": "/storage"},
        {"path": "/opt", "source": "/elsewhere/opt", "backing": "/storage"},
        {"path": "/opt", "source": "/storage/../opt", "backing": "/storage"},
        {"path": "/storage/opt/inner", "source": "/storage/opt", "backing": "/storage"},
    ],
)
def test_unsafe_entries_are_refused_before_anything_runs(tmp_path: Path, bad: dict) -> None:
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [bad]}, mounts="/storage /\n")
    assert code != 0 and calls == []


def test_duplicate_paths_are_refused(tmp_path: Path) -> None:
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry, entry]}, mounts=f"{entry['backing']} /\n")
    assert code != 0 and calls == []


def test_unmount_refuses_while_the_path_is_in_use(tmp_path: Path) -> None:
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /opt\n"
    code, out, calls = run(tmp_path, {"storage_layout_state": "absent", "storage_layout_mounts": [entry]},
                           mounts=mounts, busy=f"{entry['path']}\n")
    assert code != 0 and calls == []
    assert "is in use" in out


@pytest.mark.parametrize("state", ["absent", "teardown"])
def test_unmount_removes_only_the_fstab_line_and_the_mount_never_the_folder(tmp_path: Path, state: str) -> None:
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /opt\n"
    code, out, calls = run(tmp_path, {"storage_layout_state": state, "storage_layout_mounts": [entry]}, mounts=mounts)
    assert code == 0, out
    assert [c["state"] for c in calls] == ["absent_from_fstab", "unmounted"]
    assert "absent" not in [c["state"] for c in calls], "state absent would also delete the mount point folder"


def test_low_free_space_is_reported_and_only_stops_when_asked(tmp_path: Path) -> None:
    watched = {"storage_layout_watch_paths": ["/", "/storage"]}
    code, out, _ = run(tmp_path, watched, df="/ 100%\n/storage 71%\n")
    assert code == 0, out
    assert "Below 15% free: / (100% used)" in out and "/storage" not in out.split("Below 15% free:")[1].split("\n")[0]
    code, out, _ = run(tmp_path, {**watched, "storage_layout_fail_on_low_space": True}, df="/ 90%\n/storage 71%\n")
    assert code != 0 and "Below 15% free: / (90% used)" in out


def test_defaults_hold_no_paths_or_disks() -> None:
    """A host's layout is private and belongs in its host_vars (decided)."""
    defaults = yaml.safe_load((ROOT / "roles/storage_layout/defaults/main.yml").read_text())
    assert defaults["storage_layout_mounts"] == [] and defaults["storage_layout_watch_paths"] == []
    text = (ROOT / "roles/storage_layout/README.md").read_text()
    for private in ("/storage/home", "server1", "md0", "vgsecond"):
        assert private not in text


# --- move: true (decided: the VM move to the new drive automated once the drive is set up) ---

def vm_folder(tmp: Path) -> Path:
    """A folder like /var/lib/libvirt/images: a sparse disk, a small file, a nested folder and a hard link."""
    path = tmp / "opt"
    (path / "vm1").mkdir(parents=True)
    with open(path / "vm1" / "disk.qcow2", "wb") as fh:  # 64 MiB apparent, a few KiB used
        fh.write(b"QFI\xfb")
        fh.seek(64 * 1024 * 1024 - 4)
        fh.write(b"end!")
    (path / "vm1" / "notes.txt").write_text("keep me\n")
    os.link(path / "vm1" / "notes.txt", path / "vm1" / "notes-link.txt")
    return path


def test_move_copies_proves_sets_the_original_aside_and_mounts(tmp_path: Path) -> None:
    path = vm_folder(tmp_path)
    entry = layout(tmp_path, move=True)
    (tmp_path / "storage").mkdir()
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code == 0, out
    source = Path(entry["source"])
    premove = tmp_path / "opt.premove"
    assert (premove / "vm1" / "notes.txt").read_text() == "keep me\n"  # original kept, never deleted
    assert (source / "vm1" / "notes.txt").read_text() == "keep me\n"
    assert (source / "vm1" / "disk.qcow2").read_bytes() == (premove / "vm1" / "disk.qcow2").read_bytes()
    assert os.stat(source / "vm1" / "disk.qcow2").st_blocks * 512 < 8 * 1024 * 1024  # still sparse
    assert os.stat(source / "vm1" / "notes.txt").st_ino == os.stat(source / "vm1" / "notes-link.txt").st_ino
    assert path.is_dir() and list(path.iterdir()) == []
    assert calls == [{"path": str(path), "src": entry["source"], "fstype": "none",
                      "opts": f"bind,x-systemd.requires={entry['backing']}", "dump": "0", "passno": "0",
                      "state": "mounted"}]
    assert "copy proven identical" in out


@pytest.mark.parametrize("case", ["busy", "source_not_empty", "premove_exists", "no_room"])
def test_move_refusals_change_nothing(tmp_path: Path, case: str) -> None:
    path = vm_folder(tmp_path)
    entry = layout(tmp_path, move=True)
    source = Path(entry["source"])
    source.mkdir(parents=True)
    kwargs: dict[str, str] = {}
    if case == "busy":
        kwargs["lsof"] = str(path) + "\n"
    elif case == "source_not_empty":
        (source / "other").write_text("x")
    elif case == "premove_exists":
        (tmp_path / "opt.premove").mkdir()
    else:
        kwargs["space"] = "1000000000 20000000\n"  # 1 GB disk, 20 MB free: 15% would be crossed
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n", **kwargs)
    assert code != 0, out
    assert calls == []
    assert (path / "vm1" / "notes.txt").read_text() == "keep me\n"
    assert not (source / "vm1").exists()
    if case != "premove_exists":
        assert not (tmp_path / "opt.premove").exists()


def test_move_and_over_existing_together_are_refused(tmp_path: Path) -> None:
    vm_folder(tmp_path)
    entry = layout(tmp_path, move=True, over_existing=True)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code != 0 and "cannot both move" in out
    assert calls == []


def test_a_mounted_path_is_never_moved_again(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    entry = layout(tmp_path, move=True)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]},
                           mounts=f"{entry['backing']} /\n{entry['path']} /opt\n")
    assert code == 0, out
    assert [c["state"] for c in calls] == ["present"]
    assert not (tmp_path / "opt.premove").exists()


# --- backing filesystems by UUID ---

UUID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


def fs_entry(tmp: Path, fstype: str = "ext4") -> dict[str, str]:
    return {"path": str(tmp / "vmstore"), "uuid": UUID, "fstype": fstype}


def test_a_backing_filesystem_is_mounted_by_uuid(tmp_path: Path) -> None:
    (tmp_path / "vmstore").mkdir()
    code, out, calls = run(tmp_path, {"storage_layout_filesystems": [fs_entry(tmp_path)]},
                           blkid=f"{UUID} /dev/sdz1 ext4\n")
    assert code == 0, out
    assert calls == [{"path": str(tmp_path / "vmstore"), "src": f"UUID={UUID}", "fstype": "ext4",
                      "opts": "defaults", "dump": "0", "passno": "2", "state": "mounted"}]


def test_an_already_mounted_backing_filesystem_only_keeps_its_fstab_line(tmp_path: Path) -> None:
    (tmp_path / "vmstore").mkdir()
    code, out, calls = run(tmp_path, {"storage_layout_filesystems": [fs_entry(tmp_path)]},
                           blkid=f"{UUID} /dev/sdz1 ext4\n", mounts=f"{tmp_path / 'vmstore'} {UUID}\n")
    assert code == 0, out
    assert [c["state"] for c in calls] == ["present"]


@pytest.mark.parametrize("case", ["unknown_uuid", "wrong_type", "mount_point_has_data", "other_disk_mounted"])
def test_backing_filesystem_refusals_change_nothing(tmp_path: Path, case: str) -> None:
    (tmp_path / "vmstore").mkdir()
    blkid = f"{UUID} /dev/sdz1 ext4\n"
    mounts = ""
    if case == "unknown_uuid":
        blkid = ""
    elif case == "wrong_type":
        blkid = f"{UUID} /dev/sdz1 ntfs\n"
    elif case == "mount_point_has_data":
        (tmp_path / "vmstore" / "file").write_text("x")
    else:
        mounts = f"{tmp_path / 'vmstore'} 11111111-2222-3333-4444-555555555555\n"
    code, out, calls = run(tmp_path, {"storage_layout_filesystems": [fs_entry(tmp_path)]}, blkid=blkid, mounts=mounts)
    assert code != 0, out
    assert calls == []
    assert "Nothing was changed" in out


@pytest.mark.parametrize("bad", [{"fstype": "ntfs"}, {"uuid": "not a uuid"}, {"path": "/etc"}, {"path": "relative"}])
def test_unsafe_backing_filesystems_are_refused(tmp_path: Path, bad: dict) -> None:
    entry = {**fs_entry(tmp_path), **bad}
    code, out, calls = run(tmp_path, {"storage_layout_filesystems": [entry]}, blkid=f"{UUID} /dev/sdz1 ext4\n")
    assert code != 0, out
    assert calls == []


def test_the_filesystem_is_mounted_before_the_bind_mount_and_unmounted_after(tmp_path: Path) -> None:
    (tmp_path / "vmstore").mkdir()
    (tmp_path / "opt").mkdir()
    fs = fs_entry(tmp_path)
    entry = {"path": str(tmp_path / "opt"), "source": str(tmp_path / "vmstore" / "opt"), "backing": fs["path"]}
    variables = {"storage_layout_filesystems": [fs], "storage_layout_mounts": [entry]}
    code, out, calls = run(tmp_path, variables, blkid=f"{UUID} /dev/sdz1 ext4\n",
                           mounts=f"{fs['path']} {UUID}\n")
    assert code == 0, out
    assert [c["path"] for c in calls] == [fs["path"], entry["path"]]
    code, out, calls = run(tmp_path, {**variables, "storage_layout_state": "absent"},
                           blkid=f"{UUID} /dev/sdz1 ext4\n", mounts=f"{fs['path']} {UUID}\n")
    assert code == 0, out
    assert [c["path"] for c in calls] == [entry["path"], entry["path"], fs["path"], fs["path"]]
