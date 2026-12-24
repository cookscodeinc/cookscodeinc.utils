# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""filesystem wipe (tasks_from: wipe), end to end against stand-ins. It needs a verified disk_image record for the same
serial and size, with its image still there, and the typed serial. Every refusal must run no wipefs. Never skips."""

import json
from pathlib import Path

import pytest

from disk_standins import Machine, Outcome, make_disk, run, side_by_side, stand_ins

SIZE = 1 << 20


ARCHIVE_BYTES = 4321


def backup(tmp: Path, serial: str = "SERIAL123", size: int = SIZE, image_size: int = ARCHIVE_BYTES,
           verified: str = "cmp", image: bool = True) -> None:
    (tmp / "backups").mkdir(exist_ok=True)
    path = tmp / "backups" / f"ata-MODEL_{serial}-20261216T000000Z.img.tar.gz"
    if image:
        path.write_bytes(b"\0" * image_size)
    record = {"device": "x", "serial": serial, "model": "MODEL", "size_bytes": size, "image": str(path),
              "image_member": path.name[: -len(".tar.gz")], "image_bytes": ARCHIVE_BYTES,
              "format": "tar.gz (sparse)", "verified": verified, "created": "2026-12-16T00:00:00Z"}
    Path(str(path) + ".record.json").write_text(json.dumps(record))


def settings(tmp: Path, device: str) -> dict:
    return {"filesystem_wipe_device": device, "filesystem_wipe_records": str(tmp / "backups"),
            "filesystem_wipe_device_prefix": str(tmp / "by-id") + "/"}


def wipe(tmp: Path, device: str, answer: str | None = "SERIAL123") -> tuple[int, str, list[str]]:
    return run(tmp, "filesystem", "wipe", settings(tmp, device), answer=answer)


def wipes(log: list[str]) -> list[str]:
    return [line for line in log if line.startswith("wipefs")]


def test_a_backed_up_disk_is_wiped_partitions_first_after_the_serial_is_typed(tmp_path: Path) -> None:
    real = str(tmp_path / "dev" / "sdz")
    device, _ = make_disk(tmp_path, tree=[{"NAME": real, "TYPE": "disk"}, {"NAME": real + "1", "TYPE": "part"},
                                          {"NAME": real + "2", "TYPE": "part"}])
    backup(tmp_path)
    rc, out, log = wipe(tmp_path, device)
    assert rc == 0, out
    assert "About to ERASE every signature" in out and "SERIAL123" in out
    assert wipes(log) == [f"wipefs --all {real}1", f"wipefs --all {real}2", f"wipefs --all {real}"]


@pytest.mark.parametrize("answer", ["", "yes", "serial123", None])
def test_any_other_answer_or_no_terminal_wipes_nothing(tmp_path: Path, answer: str | None) -> None:
    device, _ = make_disk(tmp_path)
    backup(tmp_path)
    rc, out, log = wipe(tmp_path, device, answer=answer)
    assert rc != 0, out
    assert "was not confirmed" in out
    assert wipes(log) == []


NO_BACKUP: dict[str, dict | None] = {
    "no_record": None,
    "other_serial": {"serial": "OTHER999"},
    "other_size": {"size": SIZE * 2},
    "not_verified": {"verified": "none"},
    "image_gone": {"image": False},
    "image_short": {"image_size": ARCHIVE_BYTES - 1},
}
IN_USE = {
    "mounted": [{"NAME": "REAL1", "TYPE": "part", "MOUNTPOINTS": "/mnt/x"}],
    "root": [{"NAME": "REAL1", "TYPE": "part", "MOUNTPOINTS": "/"}],
    "array": [{"NAME": "REAL1", "TYPE": "part"}, {"NAME": "/dev/md0", "TYPE": "raid1"}],
    "lvm": [{"NAME": "/dev/mapper/vg-root", "TYPE": "lvm"}],
    "crypt": [{"NAME": "/dev/mapper/luks", "TYPE": "crypt"}],
}
BAD = {"not_by_id": "/dev/sdb", "partition": "BYID/ata-MODEL_SERIAL123-part1", "nothing": "", "array_by_name": "/dev/md/vmstore"}


@pytest.fixture(scope="module")
def refused(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Outcome]:
    """Every disk that must not be wiped, each on a machine of its own in one run. A person who would type the serial is
    at the terminal, so a case that is not refused is wiped."""
    top = tmp_path_factory.mktemp("refused")
    machines = {}
    for case in [*NO_BACKUP, *IN_USE, *BAD, "partition_type"]:
        tmp = top / case
        tmp.mkdir()
        real = str(tmp / "dev" / "sdz")
        tree = [{**node, "NAME": node["NAME"].replace("REAL", real)} for node in IN_USE.get(case, [])]
        device, _ = make_disk(tmp, tree=[{"NAME": real, "TYPE": "disk"}, *tree] if tree else None,
                              dtype="part" if case == "partition_type" else "disk")
        kept = NO_BACKUP.get(case, {})
        if kept is None:
            (tmp / "backups").mkdir()
        else:
            backup(tmp, **kept)
        named = BAD[case].replace("BYID", str(tmp / "by-id")) if case in BAD else device
        machines[case] = Machine(tmp, settings(tmp, named), stand_ins(tmp))
    role = {"ansible.builtin.include_role": {"name": "filesystem", "tasks_from": "wipe"}}
    return side_by_side(top, {"tasks": [role]}, machines, answer="SERIAL123")


@pytest.mark.parametrize("case", NO_BACKUP)
def test_no_verified_backup_of_this_disk_means_no_wipe(refused: dict[str, Outcome], case: str) -> None:
    machine = refused[case]
    assert machine.rc != 0, machine.out
    assert "Not safe to wipe" in machine.out
    assert "About to ERASE" not in machine.everything
    assert wipes(machine.log) == []


@pytest.mark.parametrize("case", IN_USE)
def test_a_disk_in_use_is_never_wiped(refused: dict[str, Outcome], case: str) -> None:
    machine = refused[case]
    assert machine.rc != 0, machine.out
    assert "Not safe to wipe" in machine.out
    assert wipes(machine.log) == []


@pytest.mark.parametrize("case", BAD)
def test_only_a_whole_disk_by_id_may_be_named(refused: dict[str, Outcome], case: str) -> None:
    machine = refused[case]
    assert machine.rc != 0 and "Set filesystem_wipe_device to a whole disk" in machine.out, machine.out
    assert wipes(machine.log) == []


def test_a_partition_type_device_is_never_wiped(refused: dict[str, Outcome]) -> None:
    machine = refused["partition_type"]
    assert machine.rc != 0 and "Not safe to wipe" in machine.out, machine.out
    assert wipes(machine.log) == []
