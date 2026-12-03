# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise retirement only with fake virsh and temporary storage."""

import fcntl
import hashlib
import importlib.util
import json
import os
import sys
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


def test_console_requires_both_evidence_markers() -> None:
    evidence = MOD.ConsoleEvidence(NAME)
    evidence.feed(b"Unrelated text\n")
    evidence.feed(b"Cloud-init v. 25.1 finished at Tue. Datasource DataSource")
    assert not evidence.ready
    evidence.feed(b"NoCloud [seed=/dev/sda]\n")
    assert not evidence.ready
    evidence.feed(b"\r\nagent-other login:\r\n")
    assert not evidence.ready
    evidence.feed(b"\r\nagent-fixture log")
    evidence.feed(b"in: ")
    assert evidence.ready
    evidence.feed(b"x" * 100000)
    assert len(evidence.buffer) <= 65536
    assert evidence.ready


def boot_definition(directory: Path) -> str:
    return definition(directory).replace(
        "<devices>",
        '<os><type>hvm</type><boot dev="hd"/></os><devices>'
        '<emulator>/usr/bin/qemu-system-x86_64</emulator><console type="pty"/>',
    )


@pytest.mark.parametrize(
    "extra",
    [
        '<interface type="network"/>',
        '<filesystem type="mount"/>',
        "<hostdev/>",
        '<graphics type="vnc"/>',
        '<console type="pty"><log file="/tmp/log"/></console>',
        '<serial type="tcp"/>',
    ],
)
def test_boot_rejects_extra_devices(fixture: Path, extra: str) -> None:
    xml = boot_definition(fixture)
    MOD.verify_boot_devices(xml)
    with pytest.raises(ValueError):
        MOD.verify_boot_devices(xml.replace("</devices>", extra + "</devices>"))


@pytest.mark.parametrize(
    "mode",
    [
        "success",
        "missing_console",
        "console_error",
        "shutdown_error",
        "changed_xml",
        "invalid_seed",
        "crash",
    ],
)
def test_boot_sequence(fixture: Path, mode: str) -> None:

    xml = boot_definition(fixture)
    sha = hashlib.sha256(xml.encode()).hexdigest()
    calls: list[str] = []

    def fake(*args: str) -> str:
        if args == ("list", "--all", "--uuid"):
            return IDENTITY
        if args == ("domstate", IDENTITY):
            return "shut off"
        if args == ("domstate", IDENTITY, "--reason"):
            return "shut off (shutdown)" if mode != "crash" else "shut off (crashed)"
        if args == ("list", "--all", "--autostart", "--uuid"):
            return ""
        if args == ("dumpxml", "--inactive", IDENTITY):
            return xml + "changed" if mode == "changed_xml" else xml
        raise AssertionError(args)

    def observe(*args: Any) -> Any:
        calls.append("observe")
        if mode == "console_error":
            raise OSError("console failed")
        return MOD.ConsoleObservation(True, mode != "missing_console", True)

    def stop(*args: Any) -> None:
        calls.append("shutdown")
        if mode == "shutdown_error":
            raise ValueError("shutdown timed out")

    with (
        patch.object(MOD, "boot_preflight") as preflight,
        patch.object(
            MOD, "seed_identity", return_value=MOD.SeedIdentity(1, 2, 0o600, "digest")
        ),
        patch.object(MOD.os, "fstat", return_value=SimpleNamespace(st_uid=0, st_gid=0)),
        patch.object(MOD, "restore_stopped_seed", return_value=True) as restore,
        patch.object(MOD, "verify_seed_archive") as seed_verify,
        patch.object(MOD, "check_host"),
        patch.object(MOD, "virsh", side_effect=fake),
        patch.object(MOD, "observe_console", side_effect=observe),
        patch.object(MOD, "stop_after_boot", side_effect=stop),
    ):
        if mode == "invalid_seed":
            seed_verify.side_effect = ValueError("Seed content mismatch")
        limits = MOD.BootLimits(16, 300, 90)
        if mode == "success":
            report = MOD.boot_test(NAME, IDENTITY, HOST, sha, limits)
            assert report["shutdown_verified"] is True
            assert report["seed_ownership_restored"] is True
            assert report["worker_authorized"] is False
        else:
            with pytest.raises((ValueError, OSError)) as error:
                MOD.boot_test(NAME, IDENTITY, HOST, sha, limits)
            if mode == "missing_console":
                assert (
                    "cloud_init_finished=True, serial_login_seen=False, probe_seen=True"
                    in str(error.value)
                )
        preflight.assert_called_once_with(NAME, IDENTITY, HOST, sha, 16)
        if mode in ("success", "missing_console"):
            restore.assert_called_once()
        else:
            restore.assert_not_called()
    assert calls == (
        [] if mode in {"changed_xml", "invalid_seed"} else ["observe", "shutdown"]
    )


def test_boot_action_is_opt_in() -> None:
    defaults = yaml.safe_load((PATH.parents[1] / "defaults/main.yml").read_text())
    assert defaults["libvirt_guest_boot_approved"] is False
    tasks = yaml.safe_load((PATH.parents[1] / "tasks/state/boot.yml").read_text())
    boot = next(
        task for task in tasks if task.get("register") == "libvirt_guest_boot_result"
    )
    assert boot["when"] == [
        "libvirt_guest_boot_approved | bool",
        "not ansible_check_mode",
    ]
    assert "--boot" in boot["ansible.builtin.command"]["argv"]
    assert "libvirt_guest_boot_xml.stdout | trim | hash('sha256')" in str(boot)


def test_console_transport_uses_pty_and_no_login(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise the real subprocess and PTY code without any hypervisor.
    executable = tmp_path / "fake_virsh.py"
    executable.write_text(
        "import os, sys, time\n"
        f"assert sys.argv[1:] == ['-c', 'qemu:///system', 'start', '{IDENTITY}', '--console']\n"
        "assert os.isatty(0) and os.isatty(1)\n"
        "print('Cloud-init v. 25.1 finished at Tue. Datasource DataSourceNoCloud [seed=/dev/sda]', flush=True)\n"
        "print('agent-fixture login:', flush=True)\n"
        "time.sleep(60)\n"
    )
    # The test sandbox mounts temporary storage noexec. Execute the fixture
    # using the current interpreter and preserve the real PTY transport.
    original = MOD.subprocess.Popen

    def fake_command(args: list[str], **kwargs: Any) -> Any:
        assert args[0] == "virsh"
        return original([sys.executable, str(executable), *args[1:]], **kwargs)

    monkeypatch.setattr(MOD.subprocess, "Popen", fake_command)
    assert MOD.observe_console(IDENTITY, NAME, 5).ready


@pytest.mark.parametrize(
    "mode",
    ["valid", "managed_save", "backing", "external_data", "wrong_size", "changed_xml"],
)
def test_boot_preflight_rejects_unsafe_storage(fixture: Path, mode: str) -> None:
    xml = boot_definition(fixture)
    sha = hashlib.sha256(xml.encode()).hexdigest()

    def virsh(*args: str) -> str:
        if args == ("dumpxml", "--inactive", IDENTITY):
            return xml + "changed" if mode == "changed_xml" else xml
        if args == ("dominfo", IDENTITY):
            return "Managed save: yes" if mode == "managed_save" else "Managed save: no"
        raise AssertionError(args)

    def run(*args: str) -> str:
        assert args[:5] == ("qemu-img", "info", "-f", "qcow2", "--output=json")
        data: dict[str, Any] = {"format": "qcow2", "virtual-size": 16 * 1073741824}
        if mode == "backing":
            data["backing-filename"] = "/tmp/other"
        if mode == "external_data":
            data["format-specific"] = {"data": {"data-file": "/tmp/other"}}
        if mode == "wrong_size":
            data["virtual-size"] = 1
        return json.dumps(data)

    with (
        patch.object(MOD, "lifecycle", return_value={"status": "stopped"}),
        patch.object(MOD, "virsh", side_effect=virsh),
        patch.object(MOD, "run", side_effect=run),
    ):
        if mode == "valid":
            MOD.boot_preflight(NAME, IDENTITY, HOST, sha, 16)
        else:
            with pytest.raises(ValueError):
                MOD.boot_preflight(NAME, IDENTITY, HOST, sha, 16)


def test_worker_console_requires_exact_current_result() -> None:
    nonce = "a" * 64
    evidence = MOD.ConsoleEvidence(NAME, nonce)
    evidence.feed(b"Cloud-init v. 25.1 finished at Tue. Datasource DataSourceNoCloud\n")
    evidence.feed(b"agent-fixture login:\n")
    assert not evidence.ready
    evidence.feed(
        b"COOKSCODEINC_WORKER_PROBE_V1 " + b"b" * 64 + b" " + b"a" * 64 + b"\n"
    )
    assert not evidence.ready
    digest = hashlib.sha256(("offline-worker-v1:" + nonce).encode()).hexdigest()
    line = ("COOKSCODEINC_WORKER_PROBE_V1 " + nonce + " " + digest).encode()
    evidence.feed(line + b"extra\n")
    assert not evidence.ready
    evidence.feed(line[:80])
    assert not evidence.ready
    evidence.feed(line[80:] + b"\r\n")
    assert evidence.ready


def test_worker_seed_is_bound_to_separate_approval(tmp_path: Path) -> None:
    seed = tmp_path / "user-data.yml"
    seed.write_text("#cloud-config\n")
    MOD.verify_probe_seed(seed, "")
    with pytest.raises(ValueError):
        MOD.verify_probe_seed(seed, "a" * 64)
    seed.write_text(
        "#cloud-config\n# cookscodeinc-worker-probe: "
        + "a" * 64
        + "\npath: /usr/local/lib/cookscodeinc-worker-probe.py\n"
    )
    MOD.verify_probe_seed(seed, "a" * 64)
    for nonce in ("", "b" * 64):
        with pytest.raises(ValueError):
            MOD.verify_probe_seed(seed, nonce)


@pytest.mark.parametrize(
    "mode",
    [
        "unchanged",
        "runtime_owner",
        "content_changed",
        "replaced",
        "hardlink",
        "writable",
        "other_owner",
        "extra_file",
    ],
)
def test_seed_restoration_retains_strict_storage_boundary(
    fixture: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = fixture / "seed.iso"
    seed.chmod(0o644)
    fd = os.open(seed, os.O_RDONLY | os.O_NOFOLLOW)
    real_lstat = Path.lstat
    real_fstat = os.fstat
    # Simulate only ownership changes. Real descriptors, link counts, modes,
    # inode identities and content are used in every test.
    seed_owner = [0, 0]
    chowns: list[tuple[int, int, int]] = []

    def owned(info: Any, uid: int, gid: int) -> Any:
        result = {
            name: getattr(info, name)
            for name in (
                "st_mode",
                "st_dev",
                "st_ino",
                "st_nlink",
                "st_size",
                "st_mtime_ns",
                "st_ctime_ns",
            )
        }
        return SimpleNamespace(**result, st_uid=uid, st_gid=gid)

    def fake_fstat(descriptor: int) -> Any:
        return owned(real_fstat(descriptor), *seed_owner)

    def fake_lstat(path: Path, *args: Any, **kwargs: Any) -> Any:
        info = real_lstat(path, *args, **kwargs)
        uid, gid = seed_owner if path == seed else (0, 0)
        if mode == "other_owner" and path == fixture / "disk.qcow2":
            uid = 65534
        return SimpleNamespace(
            st_mode=info.st_mode,
            st_uid=uid,
            st_gid=gid,
            st_nlink=info.st_nlink,
            st_dev=info.st_dev,
            st_ino=info.st_ino,
        )

    def fake_chown(descriptor: int, uid: int, gid: int) -> None:
        assert descriptor == fd
        chowns.append((descriptor, uid, gid))
        seed_owner[:] = [uid, gid]

    try:
        monkeypatch.setattr(MOD.os, "fstat", fake_fstat)
        monkeypatch.setattr(Path, "lstat", fake_lstat)
        monkeypatch.setattr(MOD.os, "fchown", fake_chown)
        before = MOD.seed_identity(fd)
        if mode != "unchanged":
            seed_owner[:] = [65534, 65534]
        if mode == "content_changed":
            seed.write_text("changed content")
        elif mode == "replaced":
            seed.unlink()
            seed.write_text("synthetic")
        elif mode == "hardlink":
            os.link(seed, fixture.parent / "linked-seed")
        elif mode == "writable":
            seed.chmod(0o666)
        elif mode == "extra_file":
            (fixture / "unrelated").write_text("preserve")

        if mode in ("unchanged", "runtime_owner"):
            assert MOD.restore_stopped_seed(fixture, fd, before) is (
                mode == "runtime_owner"
            )
            assert chowns == ([(fd, 0, 0)] if mode == "runtime_owner" else [])
            assert MOD.seed_identity(fd) == before
        else:
            with pytest.raises(ValueError):
                MOD.restore_stopped_seed(fixture, fd, before)
            assert not chowns
    finally:
        os.close(fd)


def test_sealed_seed_copy(tmp_path: Path) -> None:
    source = tmp_path / "seed.iso"
    source.write_bytes(b"reviewed archive bytes")
    source.chmod(0o600)
    fd = os.open(source, os.O_RDONLY)
    try:
        before = MOD.seed_identity(fd)
        copied = MOD.sealed_seed_copy(fd, before)
        try:
            assert os.pread(copied, 1024, 0) == source.read_bytes()
            assert fcntl.fcntl(copied, fcntl.F_GET_SEALS) == (
                fcntl.F_SEAL_WRITE
                | fcntl.F_SEAL_GROW
                | fcntl.F_SEAL_SHRINK
                | fcntl.F_SEAL_SEAL
            )
            with pytest.raises(OSError):
                os.pwrite(copied, b"changed", 0)
            with pytest.raises(OSError):
                os.ftruncate(copied, 1)
        finally:
            os.close(copied)
        source.write_bytes(b"changed archive bytes")
        with pytest.raises(ValueError, match="Seed changed"):
            MOD.sealed_seed_copy(fd, before)
    finally:
        os.close(fd)


@pytest.mark.parametrize(
    "failure",
    ["none", "extra_path", "duplicate_path", "wrong_content", "link", "wrong_volume"],
)
def test_seed_archive_views(failure: str) -> None:
    fd = 42
    user = b"#cloud-config\n"
    meta = b"instance-id: fixture\n"

    def output(argv: list[str], descriptor: int, limit: int) -> bytes:
        assert descriptor == fd
        assert f"/proc/self/fd/{fd}" in argv
        if "-f" == argv[-1]:
            return {
                "extra_path": b"/user-data\n/meta-data\n/vendor-data\n",
                "duplicate_path": b"/user-data\n/user-data\n/meta-data\n",
            }.get(failure, b"/user-data\n/meta-data\n")
        if "-x" in argv:
            value = user if argv[-1] == "/user-data" else meta
            assert limit == len(value)
            return b"wrong" if failure == "wrong_content" else value
        if "-type" in argv:
            return (
                b"'/meta-data'\n"
                if failure == "link"
                else b"'/user-data'\n'/meta-data'\n"
            )
        if "-find" in argv:
            assert "-no_rc" in argv
            return b"'/'\n'/user-data'\n'/meta-data'\n"
        assert argv[-1] == "-d"
        return b"Volume id: " + (
            b"wrong\n" if failure == "wrong_volume" else b"cidata\n"
        )

    with patch.object(MOD, "seed_tool_output", side_effect=output) as probe:
        if failure == "none":
            MOD.verify_seed_views(fd, user, meta)
            assert probe.call_count == 9
        else:
            with pytest.raises(ValueError):
                MOD.verify_seed_views(fd, user, meta)


def test_seed_inspector_requires_privilege_boundary() -> None:
    with (
        patch.object(MOD.os, "geteuid", return_value=65534),
        patch.object(MOD.subprocess, "Popen") as process,
    ):
        with pytest.raises(ValueError, match="Require authorized seed preflight"):
            MOD.seed_tool_output(["/usr/bin/isoinfo"], 42, 128)
        process.assert_not_called()


def test_seed_inspector_drops_identity_and_environment() -> None:
    with (
        patch.object(MOD.os, "geteuid", return_value=0),
        patch.object(MOD.subprocess, "Popen") as process,
        patch.object(MOD.select, "select", return_value=([1], [], [])),
        patch.object(MOD.os, "read", side_effect=[b"cidata", b""]),
    ):
        child = process.return_value.__enter__.return_value
        child.wait.return_value = 0
        child.poll.return_value = 0
        assert MOD.seed_tool_output(["/usr/bin/isoinfo"], 42, 128) == b"cidata"
        kwargs = process.call_args.kwargs
        assert kwargs["user"] == kwargs["group"] == 65534
        assert kwargs["extra_groups"] == []
        assert kwargs["pass_fds"] == (42,)
        assert kwargs["env"] == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
        assert kwargs["cwd"] == "/"
        assert kwargs["stderr"] == MOD.subprocess.DEVNULL
