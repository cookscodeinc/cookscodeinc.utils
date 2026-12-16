# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""disk_image, end to end: real dd and cmp copy a disk file; lsblk, findmnt and df are stand-ins. Every refusal must
write no image and no record. Never skips."""

import json
from pathlib import Path

import pytest
import yaml

from disk_standins import ROOT, make_disk, run


def settings(tmp: Path, device: str, **extra: object) -> dict:
    (tmp / "backups").mkdir(exist_ok=True)
    return {"disk_image_device": device, "disk_image_destination": str(tmp / "backups"),
            "disk_image_device_prefixes": [str(tmp / "by-id") + "/"], "disk_image_pkg_names": [], **extra}


def images(tmp: Path) -> list[Path]:
    return sorted((tmp / "backups").glob("*")) if (tmp / "backups").exists() else []


def test_a_confirmed_backup_is_an_identical_image_with_a_record(tmp_path: Path) -> None:
    device, real = make_disk(tmp_path)
    rc, out, log = run(tmp_path, "disk_image", "main", settings(tmp_path, device), answer="SERIAL123")
    assert rc == 0, out
    assert "About to copy this whole disk" in out and "SERIAL123" in out
    image = [p for p in images(tmp_path) if p.suffix == ".img"]
    assert len(image) == 1
    assert image[0].read_bytes() == Path(real).read_bytes()
    record = json.loads(Path(str(image[0]) + ".record.json").read_text())
    assert record["serial"] == "SERIAL123"
    assert record["size_bytes"] == 1 << 20
    assert record["verified"] == "cmp"
    assert record["image"] == str(image[0])
    assert any(line.startswith("cmp ") for line in log)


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


def test_a_copy_that_differs_writes_no_record(tmp_path: Path) -> None:
    device, _ = make_disk(tmp_path)
    rc, out, _ = run(tmp_path, "disk_image", "main", settings(tmp_path, device), answer="SERIAL123",
                     env_extra={"FAKE_CMP_FAIL": "1"})
    assert rc != 0, out
    assert "is NOT identical" in out
    assert [p for p in images(tmp_path) if p.name.endswith(".record.json")] == []


@pytest.mark.parametrize("case", ["mounted", "array", "lvm", "partition_mounted", "not_a_disk", "no_serial",
                                  "dest_on_disk", "dest_on_partition", "no_space"])
def test_an_unsafe_disk_or_destination_is_refused(tmp_path: Path, case: str) -> None:
    kwargs: dict = {}
    env: dict = {}
    real = str(tmp_path / "dev" / "sdz")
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
        env["FAKE_DF"] = f"{10 << 20} {1 << 20}"
    device, _ = make_disk(tmp_path, **kwargs)
    rc, out, _ = run(tmp_path, "disk_image", "main", settings(tmp_path, device), answer="SERIAL123", env_extra=env)
    assert rc != 0, out
    assert "Not safe to copy" in out
    assert "About to copy" not in out
    assert images(tmp_path) == []


@pytest.mark.parametrize("bad", [
    {"disk_image_device": "/dev/sdb"},
    {"disk_image_device": ""},
    {"disk_image_device": "BYID/ata-X-part1/../x"},
    {"disk_image_destination": ""},
    {"disk_image_destination": "relative/dir"},
    {"disk_image_destination": "/backups/../etc"},
    {"disk_image_min_free_percent": 100},
    {"disk_image_block_size": "4M; rm"},
])
def test_bad_settings_are_refused(tmp_path: Path, bad: dict) -> None:
    device, _ = make_disk(tmp_path)
    variables = settings(tmp_path, device)
    variables.update({k: (v.replace("BYID", str(tmp_path / "by-id")) if isinstance(v, str) else v)
                      for k, v in bad.items()})
    rc, out, _ = run(tmp_path, "disk_image", "main", variables, answer="SERIAL123")
    assert rc != 0, out
    assert images(tmp_path) == []


def test_a_missing_disk_is_refused(tmp_path: Path) -> None:
    (tmp_path / "by-id").mkdir()
    rc, out, _ = run(tmp_path, "disk_image", "main", settings(tmp_path, str(tmp_path / "by-id" / "ata-GONE")))
    assert rc != 0, out
    assert "does not exist" in out


def test_the_defaults_name_no_disk() -> None:
    defaults = yaml.safe_load((ROOT / "roles/disk_image/defaults/main.yml").read_text())
    assert defaults["disk_image_device"] == "" and defaults["disk_image_destination"] == ""
