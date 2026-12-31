# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""filesystem targets, run end to end against stand-ins.

The role's tasks run through ansible-playbook with blkid, wipefs, lsblk and mkfs replaced by recording scripts, on disk
files reached through a by-id style folder. Formatting erases a disk, so every refusal must run no mkfs. Never skips.
"""

from pathlib import Path

import pytest
import yaml

from disk_standins import PATH, ROOT, SUDO, Machine, Outcome, executable, play_book, side_by_side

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


TARGET = {"ansible.builtin.include_role": {"name": "filesystem", "tasks_from": "configure/01_target"}}
INPUTS = {"ansible.builtin.include_role": {"name": "filesystem", "tasks_from": "preflight/02_inputs"}}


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


def machine(tmp: Path, variables: dict, *, fs: dict | None = None, **state: str) -> Machine:
    """The machine in tmp: its stand-in programs, what its disks hold (fs) and are (sigs, types, sizes, mounted, parts)."""
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    for name, text in (("sudo", SUDO), ("blkid", BLKID), ("wipefs", WIPEFS), ("lsblk", LSBLK),
                       ("mkfs.ext4", MKFS), ("mkfs.xfs", MKFS)):
        executable(bindir / name, text)
    (tmp / "fs").mkdir(exist_ok=True)
    for name, text in (fs or {}).items():
        (tmp / "fs" / name).write_text(text)
    env = {"PATH": f"{bindir}:{PATH}", "FAKE_LOG": str(tmp / "log"), "FAKE_FS": str(tmp / "fs")}
    for name in ("sigs", "types", "sizes", "mounted", "parts"):
        (tmp / name).write_text(state.get(name, ""))
        env[f"FAKE_{name.upper()}"] = str(tmp / name)
    (tmp / "log").write_text("")
    return Machine(tmp, {"filesystem_device_prefixes": [str(tmp / "by-id") + "/"], "filesystem_format_allowed": True,
                         **variables}, env)


def one(tmp: Path, device_target: dict, *, answer: str | None = None, check: bool = False,
        **state: str) -> tuple[int, str, list[str]]:
    """The role for one target, on one machine."""
    _, variables, env = machine(tmp, {"filesystem_target": device_target}, **state)
    play = [{"hosts": "localhost", "gather_facts": False, "tasks": [TARGET]}]
    options = ["-i", "localhost,", "-e", yaml.safe_dump(variables, default_flow_style=True).strip()]
    rc, out = play_book(tmp, play, env, *options, *(["--check"] if check else []), answer=answer)
    return rc, out, (tmp / "log").read_text().splitlines()


def mkfs_runs(log: list[str]) -> list[str]:
    return [line for line in log if line.startswith("mkfs.")]


def confirmed(tmp: Path, device_target: dict, **state: str) -> tuple[int, str, list[str]]:
    """One target, with the label typed at the DANGER pause."""
    return one(tmp, device_target, answer=device_target["label"], **state)


# What a disk may hold or be, so that it is never formatted.
FOUND = {
    "another_type": "UUID=2222\nTYPE=xfs\n",
    "raid_member": "UUID=a:b:c:d\nTYPE=linux_raid_member\n",
    "encrypted": "TYPE=crypto_LUKS\n",
    "partition_table": "PTTYPE=gpt\nTYPE=swap\n",
}
ODD = {
    "mounted": {"mounted": "sdz /mnt/something"},
    "partitioned": {"parts": "sdz sdz1\n"},
    "rom": {"types": "sdz rom"},
    "loop": {"types": "sdz loop"},
}


@pytest.fixture(scope="module")
def not_formatted(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Outcome]:
    """Every target that the role must leave as it is, each on a machine of its own in one run of the role. A person who
    would type the label is at the terminal, so a disk that is not left alone is formatted."""
    top = tmp_path_factory.mktemp("not_formatted")
    approved: dict[str, object] = {"format_approved": True}
    cases: dict[str, tuple[dict, dict]] = {
        "not_approved": ({}, {}),
        **{case: (approved, {"fs": {"sdz": found}}) for case, found in FOUND.items()},
        **{case: (approved, state) for case, state in ODD.items()},
        "missed_by_blkid": (approved, {"sigs": "sdz gpt\nsdz PMBR\n"}),
        "other_size": ({**approved, "expected_size_bytes": 2000398934016}, {}),
        "other_label": (approved, {"fs": {"sdz": "UUID=1111\nLABEL=oldname\nTYPE=ext4\n"}}),
        "not_there": (approved, {}),
        "not_allowed": (approved, {}),
    }
    machines = {}
    for case, (extra, state) in cases.items():
        tmp = top / case
        tmp.mkdir()
        device = disk(tmp)
        wanted = {"filesystem_target": target(device, **extra)}
        if case == "not_there":
            wanted["filesystem_target"]["device"] = str(tmp / "by-id" / "ata-NOT_THERE")
        elif case == "not_allowed":
            wanted["filesystem_format_allowed"] = False
        machines[case] = machine(tmp, wanted, **state)
    return side_by_side(top, {"tasks": [TARGET]}, machines, answer="vmstore")


def test_a_blank_disk_is_not_formatted_without_approval(not_formatted: dict[str, Outcome]) -> None:
    done = not_formatted["not_approved"]
    assert done.rc != 0, done.out
    assert "needs format_approved: true" in done.out
    assert mkfs_runs(done.log) == []


@pytest.fixture(scope="module")
def formatted(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str, tuple[int, str, list[str]]]:
    """An approved blank disk whose label was typed: its machine's folder, the disk, and what that run said and did."""
    tmp = tmp_path_factory.mktemp("formatted")
    device = disk(tmp)
    return tmp, device, confirmed(tmp, target(device, format_approved=True))


def test_an_approved_blank_disk_is_formatted_after_the_label_is_typed(formatted) -> None:
    _, device, (rc, out, log) = formatted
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


def test_a_second_run_adopts_the_filesystem_and_changes_nothing(formatted) -> None:
    tmp, device, first = formatted
    assert first[0] == 0
    rc, out, log = one(tmp, target(device, format_approved=True))  # no terminal: adopting never pauses
    assert rc == 0, out
    assert mkfs_runs(log) == []
    assert "changed=0" in out
    assert "About to ERASE" not in out
    assert "UUID f00dfeed-0000-4000-8000-000000000001" in out


def test_an_adopted_filesystem_with_another_label_is_kept_with_a_warning(not_formatted: dict[str, Outcome]) -> None:
    done = not_formatted["other_label"]
    assert done.rc == 0, done.out
    assert mkfs_runs(done.log) == []
    assert "labelled 'oldname'" in done.out


@pytest.mark.parametrize("case", FOUND)
def test_anything_else_on_the_disk_is_never_formatted_even_with_approval(
    not_formatted: dict[str, Outcome], case: str
) -> None:
    done = not_formatted[case]
    assert done.rc != 0, done.out
    assert "never formatted" in done.out
    assert mkfs_runs(done.log) == []


def test_a_signature_blkid_misses_still_stops_formatting(not_formatted: dict[str, Outcome]) -> None:
    done = not_formatted["missed_by_blkid"]
    assert done.rc != 0, done.out
    assert "gpt" in done.out
    assert mkfs_runs(done.log) == []


@pytest.mark.parametrize("case", ODD)
def test_a_mounted_partitioned_or_odd_device_is_never_formatted(not_formatted: dict[str, Outcome], case: str) -> None:
    done = not_formatted[case]
    assert done.rc != 0, done.out
    assert "not safe to format" in done.out
    assert mkfs_runs(done.log) == []


def test_the_expected_size_must_match(tmp_path: Path, not_formatted: dict[str, Outcome]) -> None:
    done = not_formatted["other_size"]
    assert done.rc != 0, done.out
    assert "expected 2000398934016" in done.out
    assert mkfs_runs(done.log) == []
    device = disk(tmp_path)
    rc, out, log = confirmed(tmp_path, target(device, format_approved=True, expected_size_bytes=1000204886016))
    assert rc == 0, out
    assert len(mkfs_runs(log)) == 1


def test_an_md_array_can_be_formatted(tmp_path: Path) -> None:
    device = disk(tmp_path, "md127")
    rc, out, log = confirmed(tmp_path, target(device, format_approved=True), types="md127 raid1")
    assert rc == 0, out
    assert len(mkfs_runs(log)) == 1


def test_a_missing_device_stops_the_run(not_formatted: dict[str, Outcome]) -> None:
    done = not_formatted["not_there"]
    assert done.rc != 0, done.out
    assert "does not exist" in done.out
    assert mkfs_runs(done.log) == []


def test_check_mode_never_formats(tmp_path: Path) -> None:
    device = disk(tmp_path)
    rc, out, log = one(tmp_path, target(device, format_approved=True), check=True)
    assert rc == 0, out
    assert mkfs_runs(log) == []
    assert "About to ERASE" not in out


BAD = {
    "not_by_id": {"device": "/dev/sdb"},
    "folder": {"device": "BYID/"},
    "dots": {"device": "BYID/../sda"},
    "type": {"type": "ntfs"},
    "long_label": {"label": "label-longer-than-12"},
    "no_label": {"label": ""},
    "no_size": {"expected_size_bytes": 0},
}


@pytest.fixture(scope="module")
def checked(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Outcome]:
    """The role's look at the settings, for lists of targets that need nothing from each other, in one run."""
    top = tmp_path_factory.mktemp("checked")
    machines = {}
    for case in [*BAD, "device_twice", "label_twice", "good"]:
        tmp = top / case
        tmp.mkdir()
        a, b = disk(tmp, "sdy"), disk(tmp, "sdz")
        if case in BAD:
            bad = {k: v.replace("BYID", str(tmp / "by-id")) if isinstance(v, str) else v for k, v in BAD[case].items()}
            targets = [{**target(b, format_approved=True), **bad}]
        else:
            targets = {
                "device_twice": [target(a), target(a, label="other")],
                "label_twice": [target(a), target(b)],
                "good": [target(a), target(b, type="xfs", label="data_2", expected_size_bytes=5)],
            }[case]
        machines[case] = machine(tmp, {"filesystem_targets": targets})
    return side_by_side(top, {"tasks": [INPUTS]}, machines)


@pytest.mark.parametrize("case", BAD)
def test_bad_settings_are_refused(checked: dict[str, Outcome], case: str) -> None:
    done = checked[case]
    assert done.rc != 0 and "a target needs a device under" in done.out, done.out
    assert mkfs_runs(done.log) == []


def test_a_device_or_label_listed_twice_is_refused(checked: dict[str, Outcome]) -> None:
    for done in (checked["device_twice"], checked["label_twice"]):
        assert done.rc != 0, done.out
        assert "only once" in done.out


def test_good_settings_pass(checked: dict[str, Outcome]) -> None:
    assert checked["good"].rc == 0, checked["good"].out


@pytest.fixture(scope="module")
def removed(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Outcome]:
    top = tmp_path_factory.mktemp("removed")
    machines = {}
    for state in ("absent", "teardown"):
        (top / state).mkdir()
        wanted = {"filesystem_state": state, "filesystem_targets": [target(disk(top / state))]}
        machines[state] = machine(top / state, wanted, fs={"sdz": "UUID=1\nTYPE=ext4\nLABEL=vmstore\n"})
    role = {"ansible.builtin.include_role": {"name": "filesystem"}}
    return side_by_side(top, {"gather_facts": True, "tasks": [role]}, machines)


@pytest.mark.parametrize("state", ["absent", "teardown"])
def test_absent_and_teardown_touch_no_device(removed: dict[str, Outcome], state: str) -> None:
    done = removed[state]
    assert done.rc == 0, done.out
    # Fact gathering runs its own lsblk and blkid; the role itself reads and writes no device.
    assert [line for line in done.log if "--probe" in line or line.startswith(("wipefs", "mkfs."))] == []
    assert "no filesystem is erased" in done.out


def test_a_play_that_does_not_allow_formatting_only_warns(not_formatted: dict[str, Outcome]) -> None:
    done = not_formatted["not_allowed"]
    assert done.rc == 0, done.out
    assert "is blank. This play does not format" in done.out
    assert "About to ERASE" not in done.everything
    assert mkfs_runs(done.log) == []


def test_the_default_play_never_formats() -> None:
    defaults = yaml.safe_load((ROOT / "roles/filesystem/defaults/main.yml").read_text())
    assert defaults["filesystem_format_allowed"] is False
