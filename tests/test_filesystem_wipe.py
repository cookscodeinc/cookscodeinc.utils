# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""filesystem wipe (tasks_from: wipe), end to end against stand-ins. It needs a verified disk_image record for the same
serial and size, with its image still there, and the typed serial. Every refusal must run no wipefs. Never skips."""

import json
from pathlib import Path

import pytest

from disk_standins import make_disk, run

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


def wipe(tmp: Path, device: str, answer: str | None = "SERIAL123") -> tuple[int, str, list[str]]:
    return run(tmp, "filesystem", "wipe", {"filesystem_wipe_device": device,
                                           "filesystem_wipe_records": str(tmp / "backups"),
                                           "filesystem_wipe_device_prefix": str(tmp / "by-id") + "/"}, answer=answer)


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


@pytest.mark.parametrize("case", ["no_record", "other_serial", "other_size", "not_verified", "image_gone",
                                  "image_short"])
def test_no_verified_backup_of_this_disk_means_no_wipe(tmp_path: Path, case: str) -> None:
    device, _ = make_disk(tmp_path)
    if case == "other_serial":
        backup(tmp_path, serial="OTHER999")
    elif case == "other_size":
        backup(tmp_path, size=SIZE * 2)
    elif case == "not_verified":
        backup(tmp_path, verified="none")
    elif case == "image_gone":
        backup(tmp_path, image=False)
    elif case == "image_short":
        backup(tmp_path, image_size=ARCHIVE_BYTES - 1)
    else:
        (tmp_path / "backups").mkdir()
    rc, out, log = wipe(tmp_path, device)
    assert rc != 0, out
    assert "Not safe to wipe" in out
    assert "About to ERASE" not in out
    assert wipes(log) == []


@pytest.mark.parametrize("tree_case", ["mounted", "root", "array", "lvm", "crypt"])
def test_a_disk_in_use_is_never_wiped(tmp_path: Path, tree_case: str) -> None:
    real = str(tmp_path / "dev" / "sdz")
    tree = {
        "mounted": [{"NAME": real, "TYPE": "disk"}, {"NAME": real + "1", "TYPE": "part", "MOUNTPOINTS": "/mnt/x"}],
        "root": [{"NAME": real, "TYPE": "disk"}, {"NAME": real + "1", "TYPE": "part", "MOUNTPOINTS": "/"}],
        "array": [{"NAME": real, "TYPE": "disk"}, {"NAME": real + "1", "TYPE": "part"},
                  {"NAME": "/dev/md0", "TYPE": "raid1"}],
        "lvm": [{"NAME": real, "TYPE": "disk"}, {"NAME": "/dev/mapper/vg-root", "TYPE": "lvm"}],
        "crypt": [{"NAME": real, "TYPE": "disk"}, {"NAME": "/dev/mapper/luks", "TYPE": "crypt"}],
    }[tree_case]
    device, _ = make_disk(tmp_path, tree=tree)
    backup(tmp_path)
    rc, out, log = wipe(tmp_path, device)
    assert rc != 0, out
    assert "Not safe to wipe" in out
    assert wipes(log) == []


@pytest.mark.parametrize("bad", ["/dev/sdb", "BYID/ata-MODEL_SERIAL123-part1", "", "/dev/md/vmstore"])
def test_only_a_whole_disk_by_id_may_be_named(tmp_path: Path, bad: str) -> None:
    make_disk(tmp_path)
    backup(tmp_path)
    rc, out, log = wipe(tmp_path, bad.replace("BYID", str(tmp_path / "by-id")))
    assert rc != 0, out
    assert wipes(log) == []


def test_a_partition_type_device_is_never_wiped(tmp_path: Path) -> None:
    device, _ = make_disk(tmp_path, dtype="part")
    backup(tmp_path)
    rc, out, log = wipe(tmp_path, device)
    assert rc != 0, out
    assert wipes(log) == []
