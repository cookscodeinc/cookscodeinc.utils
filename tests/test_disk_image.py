# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""disk_image, end to end: real dd and cmp copy a disk file; lsblk, findmnt and df are stand-ins. Every refusal must
write no image and no record. Never skips."""

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from disk_standins import ROOT, Machine, Outcome, make_disk, run, side_by_side, stand_ins


def settings(tmp: Path, device: str, **extra: object) -> dict:
    (tmp / "backups").mkdir(exist_ok=True)
    return {"disk_image_device": device, "disk_image_destination": str(tmp / "backups"),
            "disk_image_device_prefixes": [str(tmp / "by-id") + "/"], "disk_image_pkg_names": [], **extra}


def images(tmp: Path, folder: str = "disk-images") -> list[Path]:
    path = tmp / "backups" / folder if folder else tmp / "backups"
    return sorted(p for p in path.glob("*") if p.is_file()) if path.exists() else []


@pytest.fixture(scope="module")
def confirmed(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str, list[str]]:
    """One confirmed backup, for the tests that only look at it: its folder, what Ansible said, the log."""
    tmp = tmp_path_factory.mktemp("confirmed")
    device, _ = make_disk(tmp)
    rc, out, log = run(tmp, "disk_image", "main", settings(tmp, device), answer="SERIAL123")
    assert rc == 0, out
    return tmp, out, log


def test_a_confirmed_backup_is_a_verified_img_tar_gz_with_a_record(confirmed: tuple[Path, str, list[str]]) -> None:
    tmp, out, log = confirmed
    assert "About to copy this whole disk" in out and "SERIAL123" in out
    files = images(tmp)
    archives = [p for p in files if p.name.endswith(".img.tar.gz")]
    assert len(archives) == 1
    assert [p for p in files if p.suffix == ".img"] == []  # the temporary image is gone; the archive holds it
    member = archives[0].name[: -len(".tar.gz")]
    unpacked = subprocess.run(["tar", "--extract", "--to-stdout", "--gzip", "--file", str(archives[0]), member],
                              capture_output=True, check=True).stdout
    assert unpacked == (tmp / "dev/sdz").read_bytes()
    record = json.loads(Path(str(archives[0]) + ".record.json").read_text())
    assert record["serial"] == "SERIAL123"
    assert record["size_bytes"] == 1 << 20
    assert record["verified"] == "cmp"
    assert record["image"] == str(archives[0])
    assert record["image_member"] == member
    assert record["image_bytes"] == archives[0].stat().st_size
    assert len([line for line in log if line.startswith("cmp ")]) == 2  # the image, then the archive


def test_a_mostly_empty_disk_makes_a_small_archive(tmp_path: Path) -> None:
    device, real = make_disk(tmp_path, size=8 << 20)
    data = bytearray(8 << 20)
    data[:4096] = b"x" * 4096
    Path(real).write_bytes(bytes(data))
    rc, out, _ = run(tmp_path, "disk_image", "main", settings(tmp_path, device), answer="SERIAL123")
    assert rc == 0, out
    archive = [p for p in images(tmp_path) if p.name.endswith(".img.tar.gz")][0]
    assert archive.stat().st_size < 1 << 20


@pytest.mark.parametrize("answer", ["", "yes", "serial123", "SERIAL12"])
def test_any_other_answer_copies_nothing(tmp_path: Path, answer: str) -> None:
    device, _ = make_disk(tmp_path)
    rc, out, _ = run(tmp_path, "disk_image", "main", settings(tmp_path, device), answer=answer)
    assert rc != 0, out
    assert "was not confirmed" in out
    assert images(tmp_path) == []


def test_a_run_with_no_terminal_copies_nothing(tmp_path: Path) -> None:
    device, _ = make_disk(tmp_path)
    rc, out, _ = run(tmp_path, "disk_image", "main", settings(tmp_path, device))
    assert rc != 0, out
    assert "was not confirmed" in out
    assert images(tmp_path) == []


def test_a_copy_that_differs_leaves_no_files_and_no_record(tmp_path: Path) -> None:
    device, _ = make_disk(tmp_path)
    rc, out, _ = run(tmp_path, "disk_image", "main", settings(tmp_path, device), answer="SERIAL123",
                     env_extra={"FAKE_CMP_FAIL": "1"})
    assert rc != 0, out
    assert "FAILED" in out and "partial" in out
    assert images(tmp_path) == []


def unsafe(tmp: Path, case: str) -> tuple[str, dict]:
    """A disk that must not be copied, or whose image has no place; its by-id path and the stand-ins' environment."""
    kwargs: dict = {}
    env: dict = {}
    real = str(tmp / "dev" / "sdz")
    if case == "mounted":
        kwargs["tree"] = [{"NAME": real, "TYPE": "disk", "MOUNTPOINTS": "/mnt/x"}]
    elif case == "array":
        kwargs["tree"] = [{"NAME": real, "TYPE": "disk"}, {"NAME": real + "1", "TYPE": "part"},
                          {"NAME": "/dev/md127", "TYPE": "raid1"}]
    elif case == "lvm":
        kwargs["tree"] = [{"NAME": real, "TYPE": "disk"}, {"NAME": "/dev/mapper/vg-x", "TYPE": "lvm"}]
    elif case == "partition_mounted":
        kwargs["tree"] = [{"NAME": real, "TYPE": "disk"}, {"NAME": real + "1", "TYPE": "part", "MOUNTPOINTS": "/"}]
    elif case == "not_a_disk":
        kwargs["dtype"] = "part"
    elif case == "no_serial":
        kwargs["serial"] = ""
    elif case == "dest_on_disk":
        env["FAKE_DEST_SOURCE"] = real
    elif case == "dest_on_partition":
        env["FAKE_DEST_SOURCE"] = real + "1"
    elif case == "no_space":
        env["FAKE_DF"] = f"{100 << 20} {(1 << 20) + (1 << 19)}"  # room for the image, not image + archive
    return make_disk(tmp, **kwargs)[0], env


UNSAFE = ["mounted", "array", "lvm", "partition_mounted", "not_a_disk", "no_serial", "dest_on_disk",
          "dest_on_partition", "no_space"]
BAD = {
    "not_by_id": {"disk_image_device": "/dev/sdb"},
    "no_device": {"disk_image_device": ""},
    "device_with_dots": {"disk_image_device": "BYID/ata-X-part1/../x"},
    "no_destination": {"disk_image_destination": ""},
    "relative_destination": {"disk_image_destination": "relative/dir"},
    "destination_with_dots": {"disk_image_destination": "/backups/../etc"},
    "free_percent": {"disk_image_min_free_percent": 100},
    "block_size": {"disk_image_block_size": "4M; rm"},
}
BAD_FOLDERS = {"up": "../etc", "two_levels": "a/b", "dots": "..", "hidden": ".hidden", "space": "a b"}


@pytest.fixture(scope="module")
def refused(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Outcome]:
    """Every case the role must refuse, each on a machine of its own in one run of the role. A person who would type
    the serial is at the terminal, so a case that is not refused gets its image."""
    top = tmp_path_factory.mktemp("refused")
    machines = {}
    for case in [*UNSAFE, *BAD, *BAD_FOLDERS, "gone"]:
        tmp = top / case
        tmp.mkdir()
        device, env = unsafe(tmp, case)
        variables = settings(tmp, device)
        if case in BAD:
            variables |= {k: v.replace("BYID", str(tmp / "by-id")) if isinstance(v, str) else v
                          for k, v in BAD[case].items()}
        elif case in BAD_FOLDERS:
            variables["disk_image_subdirectory"] = BAD_FOLDERS[case]
        elif case == "gone":
            variables["disk_image_device"] = str(tmp / "by-id" / "ata-GONE")
        machines[case] = Machine(tmp, variables, stand_ins(tmp, env))
    role = {"ansible.builtin.include_role": {"name": "disk_image"}, "vars": {"disk_image_pkg_names": []}}
    return side_by_side(top, {"tasks": [role]}, machines, answer="SERIAL123")


@pytest.mark.parametrize("case", UNSAFE)
def test_an_unsafe_disk_or_destination_is_refused(refused: dict[str, Outcome], case: str) -> None:
    machine = refused[case]
    assert machine.rc != 0, machine.out
    assert "Not safe to copy" in machine.out
    assert "About to copy" not in machine.everything
    assert images(machine.folder) == []


@pytest.mark.parametrize("case", BAD)
def test_bad_settings_are_refused(refused: dict[str, Outcome], case: str) -> None:
    machine = refused[case]
    assert machine.rc != 0 and "Set disk_image_device to a whole disk" in machine.out, machine.out
    assert images(machine.folder) == []


def test_a_missing_disk_is_refused(refused: dict[str, Outcome]) -> None:
    machine = refused["gone"]
    assert machine.rc != 0, machine.out
    assert "does not exist" in machine.out


def test_the_defaults_name_no_disk() -> None:
    defaults = yaml.safe_load((ROOT / "roles/disk_image/defaults/main.yml").read_text())
    assert defaults["disk_image_device"] == "" and defaults["disk_image_destination"] == ""


def test_backups_go_into_the_disk_images_folder(confirmed: tuple[Path, str, list[str]]) -> None:
    tmp, _, _ = confirmed
    folder = tmp / "backups" / "disk-images"
    assert oct(folder.stat().st_mode & 0o777) == "0o700"
    assert len([p for p in folder.iterdir() if p.name.endswith(".img.tar.gz")]) == 1
    assert [p.name for p in (tmp / "backups").iterdir()] == ["disk-images"]  # nothing at the top


def test_another_or_no_subdirectory(tmp_path: Path) -> None:
    device, _ = make_disk(tmp_path)
    rc, out, _ = run(tmp_path, "disk_image", "main",
                     settings(tmp_path, device, disk_image_subdirectory="old-drives"), answer="SERIAL123")
    assert rc == 0, out
    assert len([p for p in images(tmp_path, "old-drives") if p.name.endswith(".img.tar.gz")]) == 1
    rc, out, _ = run(tmp_path, "disk_image", "main",
                     settings(tmp_path, device, disk_image_subdirectory=""), answer="SERIAL123")
    assert rc == 0, out
    assert len([p for p in images(tmp_path, "") if p.name.endswith(".img.tar.gz")]) == 1


@pytest.mark.parametrize("case", BAD_FOLDERS)
def test_a_subdirectory_must_be_one_plain_folder_name(refused: dict[str, Outcome], case: str) -> None:
    machine = refused[case]
    assert machine.rc != 0 and "Set disk_image_device to a whole disk" in machine.out, machine.out
    assert not (machine.folder / "backups" / "etc").exists()
    assert images(machine.folder, "") == []
