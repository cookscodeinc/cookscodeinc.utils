# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise retirement only with fake virsh and temporary storage."""

import importlib.util
import os
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
import yaml

PATH = (
    Path(__file__).resolve().parents[1]
    / "roles/libvirt_guest/files/disposable_guest_lifecycle.py"
)
SPEC = importlib.util.spec_from_file_location("disposable_guest_lifecycle", PATH)
assert SPEC is not None and SPEC.loader is not None
MOD: ModuleType = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)
NAME = "agent-fixture"
IDENTITY = "11111111-1111-4111-8111-111111111111"
HOST = "22222222-2222-4222-8222-222222222222"


def definition(directory: Path) -> str:
    return (
        f'<domain type="kvm"><name>{NAME}</name><uuid>{IDENTITY}</uuid><devices>'
        f'<disk type="file" device="disk"><source file="{directory}/disk.qcow2"/></disk>'
        f'<disk type="file" device="cdrom"><source file="{directory}/seed.iso"/></disk>'
        '<audio type="none" id="1"/></devices></domain>'
    )


@pytest.fixture
def fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / NAME
    directory.mkdir(mode=0o700)
    for filename in MOD.FILES:
        path = directory / filename
        path.write_text(
            definition(directory) if filename == "domain.xml" else "synthetic"
        )
        path.chmod(0o600)
    # Simulate root ownership only; preserve actual file type and link count.
    real_lstat = Path.lstat

    def owned(path: Path, *args: Any, **kwargs: Any) -> Any:
        info = real_lstat(path, *args, **kwargs)
        mode = info.st_mode
        if path in directory.parents:
            mode &= ~0o022
        return SimpleNamespace(
            st_mode=mode,
            st_uid=0,
            st_nlink=info.st_nlink,
            st_dev=info.st_dev,
            st_ino=info.st_ino,
        )

    monkeypatch.setattr(Path, "lstat", owned)
    monkeypatch.setattr(MOD, "ROOT", tmp_path)
    return directory


@pytest.mark.parametrize(
    "mode",
    [
        "inspect",
        "teardown",
        "running",
        "other",
        "snapshot",
        "autostart",
        "wrong_disk",
        "link",
        "extra",
        "undefine_failure",
    ],
)
def test_lifecycle(fixture: Path, mode: str) -> None:
    domains = [IDENTITY]
    if mode == "other":
        domains.append(HOST)
    calls: list[tuple[tuple[str, ...], bool]] = []
    if mode == "link":
        (fixture / "seed.iso").unlink()
        (fixture / "seed.iso").symlink_to(fixture / "disk.qcow2")
    if mode == "extra":
        (fixture / "unrelated").write_text("preserve")

    def fake(*args: str, write: bool = False) -> str:
        calls.append((args, write))
        if args[:2] == ("list", "--all"):
            if "--autostart" in args:
                return IDENTITY if mode == "autostart" else ""
            return "\n".join(domains)
        if args[0] == "domstate":
            return "running" if mode == "running" else "shut off"
        if args[0] == "snapshot-list":
            return "snapshot" if mode == "snapshot" else ""
        if args[0] == "dumpxml":
            xml = definition(fixture)
            return (
                xml.replace("disk.qcow2", "other.qcow2")
                if mode == "wrong_disk"
                else xml
            )
        if args == ("undefine", IDENTITY) and write:
            if mode == "undefine_failure":
                raise OSError("refused")
            domains.clear()
            return ""
        raise AssertionError(args)

    with (
        patch.object(MOD.os, "geteuid", return_value=0),
        patch.object(MOD, "check_host"),
        patch.object(MOD, "virsh", side_effect=fake),
    ):
        if mode in ("inspect", "teardown"):
            result = MOD.lifecycle(NAME, IDENTITY, HOST, mode == "teardown")
            assert result["changed"] is (mode == "teardown")
            assert result["boot_authorized"] is False
            if mode == "teardown":
                assert not fixture.exists()
                assert MOD.lifecycle(NAME, IDENTITY, HOST, True)["changed"] is False
            else:
                assert result["devices"] == ["audio", "disk", "disk"]
        else:
            with pytest.raises((ValueError, OSError)):
                MOD.lifecycle(NAME, IDENTITY, HOST, True)
            assert fixture.exists()
            assert (fixture / "disk.qcow2").read_text() == "synthetic"
    writes = [args for args, write in calls if write]
    assert writes == (
        [("undefine", IDENTITY)] if mode in ("teardown", "undefine_failure") else []
    )


def test_hardlink_rejected(fixture: Path) -> None:
    (fixture / "seed.iso").unlink()
    os.link(fixture / "disk.qcow2", fixture / "seed.iso")
    with pytest.raises(ValueError, match="Unsafe fixture file"):
        MOD.check_directory(fixture)


def test_wrong_host_rejected_before_domain_query() -> None:
    with (
        patch.object(MOD.os, "geteuid", return_value=0),
        patch.object(MOD, "check_host", side_effect=ValueError("wrong host")),
        patch.object(MOD, "virsh") as virsh,
        pytest.raises(ValueError, match="wrong host"),
    ):
        MOD.lifecycle(NAME, IDENTITY, HOST, True)
    virsh.assert_not_called()


def test_no_personal_fixture_identity_in_public_defaults() -> None:

    defaults = yaml.safe_load((PATH.parents[1] / "defaults/main.yml").read_text())
    assert defaults["libvirt_guest_expected_uuid"] == ""
    assert defaults["libvirt_guest_expected_host_uuid"] == ""
    assert defaults["libvirt_guest_teardown_approved"] is False
