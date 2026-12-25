# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_guest's out-of-box repair of a Windows guest, run end to end through ansible-playbook.

virsh and the libguestfs Python bindings are stand-ins: virsh keeps the guest's state in a file and records every
call; guestfs serves a folder as the guest's C: drive. The owner's example-vm
(2026-12-17) installed Windows and then waited at "Is this the right country or region?" forever.
"""

import socket
from pathlib import Path

import pytest

from disk_standins import closed_port, executable, run

VIRSH = """#!/bin/sh
echo "virsh $*" >> "$FAKE_LOG"
case "$3" in
  domblkinfo) printf '%b\\n' "$FAKE_BLKINFO" ;;
  domstate) cat "$FAKE_STATE" ;;
  shutdown) if [ -z "$FAKE_IGNORE_SHUTDOWN" ]; then echo "shut off" > "$FAKE_STATE"; fi ;;
  destroy) echo "shut off" > "$FAKE_STATE" ;;
  start) echo "running" > "$FAKE_STATE" ;;
esac
"""
# The libguestfs Python bindings: a folder stands in for the guest's C: drive. $FAKE_GUESTFS_ERROR makes launch fail
# the way a disk libguestfs cannot open does.
GUESTFS = """import os
def log(line):
    open(os.environ["FAKE_LOG"], "a").write("guestfs " + line + "\\n")
class GuestFS:
    def __init__(self, python_return_dict=False):
        self.root, self.readonly, self.backend = os.environ["FAKE_GUEST"], None, None
    def set_backend(self, backend):
        self.backend = backend
    def add_drive_opts(self, disk, format=None, readonly=False):
        self.readonly = readonly
        log(f"add_drive {disk} format={format} readonly={readonly} backend={self.backend}")
    def launch(self):
        if os.environ.get("FAKE_GUESTFS_ERROR"):
            raise RuntimeError(os.environ["FAKE_GUESTFS_ERROR"])
    def inspect_os(self):
        return ["/dev/sda3"]
    def inspect_get_type(self, root):
        return "windows"
    def inspect_get_mountpoints(self, root):
        return {"/": "/dev/sda3"}
    def mount_ro(self, device, where):
        log(f"mount_ro {device}")
    def mount_options(self, options, device, where):
        assert not self.readonly
        log(f"mount_options {options} {device}")
    def mount(self, device, where):
        log(f"mount {device}")
    def _real(self, path):
        return os.path.join(self.root, path.lstrip("/"))
    def is_dir(self, path):
        return os.path.isdir(self._real(path))
    def is_file(self, path):
        return os.path.isfile(self._real(path))
    def ls(self, path):
        return sorted(os.listdir(self._real(path)))
    def read_file(self, path):
        return open(self._real(path), "rb").read()
    def write(self, path, content):
        assert not self.readonly, "write on a read-only drive"
        log(f"write {path}")
        open(self._real(path), "wb").write(content)
    def sync(self): pass
    def umount_all(self): pass
    def shutdown(self): pass
    def close(self): pass
"""
INSTALLED = "Capacity:       85899345920\\nAllocation:     15334465536\\nPhysical:       15330467840"
EMPTY = "Capacity:       85899345920\\nAllocation:     200704\\nPhysical:       196928"
BROKEN = """<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
  <settings pass="windowsPE">
    <component name="Microsoft-Windows-International-Core-WinPE"><UILanguage>en-US</UILanguage></component>
  </settings>
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-Shell-Setup"><AutoLogon><Enabled>true</Enabled></AutoLogon></component>
  </settings>
</unattend>
"""
LOCALE = 'name="Microsoft-Windows-International-Core"'


def _run(tmp: Path, *, blkinfo: str = INSTALLED, answer: str | None = BROKEN, port: int | None = None,
         env: dict | None = None, **settings) -> tuple[int, str, list[str], Path]:
    (tmp / "bin").mkdir(exist_ok=True)
    executable(tmp / "bin" / "virsh", VIRSH)
    (tmp / "py").mkdir(exist_ok=True)
    (tmp / "py" / "guestfs.py").write_text(GUESTFS)
    panther = tmp / "guest" / "Windows" / "Panther"
    panther.mkdir(parents=True, exist_ok=True)
    if answer is not None:
        (panther / "unattend.xml").write_text(answer)
    (tmp / "state").write_text(settings.pop("state", "running") + "\n")
    variables = {
        "libvirt_guest_uri": "qemu:///system",
        "libvirt_guest_name": "example-vm",
        "libvirt_guest_disk": "/var/lib/libvirt/images/example-vm/disk.qcow2",
        "libvirt_guest_windows_unstarted_bytes": 268435456,
        "libvirt_guest_windows_ssh_host": "127.0.0.1",
        "libvirt_guest_windows_ssh_probe_seconds": 1,
        "libvirt_guest_windows_shutdown_seconds": 5,
        "libvirt_guest_windows_repair_install_tools": False,
        **settings,
    }
    with closed_port() as closed:
        variables = {"libvirt_guest_windows_ssh_port": port or closed, **variables}
        rc, out, log = run(tmp, "libvirt_guest", "state/windows_oobe_repair.yml", variables,
                           env_extra={"FAKE_BLKINFO": blkinfo, "FAKE_STATE": str(tmp / "state"),
                                      "FAKE_GUEST": str(tmp / "guest"), "PYTHONPATH": str(tmp / "py"),
                                      **(env or {})})
    return rc, out, log, panther / "unattend.xml"


def _touched(log: list[str]) -> bool:
    return any(w in line for line in log for w in (" shutdown ", " destroy ", " start ", "readonly=False", " write "))


def test_the_port_of_a_guest_that_is_down_refuses_and_nobody_else_can_have_it() -> None:
    with closed_port() as port:
        with socket.socket() as probe, pytest.raises(ConnectionRefusedError):
            probe.connect(("127.0.0.1", port))
        with socket.socket() as other, pytest.raises(OSError, match="in use"):
            other.bind(("127.0.0.1", port))


def test_a_guest_stuck_in_out_of_box_setup_is_repaired_and_restarted(tmp_path: Path) -> None:
    rc, out, log, saved = _run(tmp_path)
    assert rc == 0, out[-3000:]
    text = saved.read_text()
    assert text.count(LOCALE) == 1 and "<InputLocale>en-US</InputLocale>" in text
    assert text.index(LOCALE) > text.index('<settings pass="oobeSystem">')
    assert "<AutoLogon><Enabled>true</Enabled></AutoLogon>" in text, "the rest of the answer file is kept"
    calls = [line.split()[3] for line in log if line.startswith("virsh") and len(line.split()) > 3]
    assert calls.index("shutdown") < calls.index("start")
    assert not any(" destroy " in line for line in log)
    write = next(i for i, line in enumerate(log) if line.startswith("guestfs write "))
    assert write < next(i for i, line in enumerate(log) if " start " in line)
    assert any("mount_options remove_hiberfile /dev/sda3" in line for line in log), "a hibernated C: can be written"
    assert all("backend=direct" in line for line in log if " add_drive " in line)
    assert (tmp_path / "state").read_text().strip() == "running"


def test_a_guest_that_ignores_the_shutdown_is_powered_off_first(tmp_path: Path) -> None:
    rc, out, log, saved = _run(tmp_path, env={"FAKE_IGNORE_SHUTDOWN": "1"})
    assert rc == 0, out[-3000:]
    assert any(" destroy " in line for line in log)
    assert LOCALE in saved.read_text()


def test_a_guest_that_answers_ssh_is_never_touched(tmp_path: Path) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        rc, out, log, saved = _run(tmp_path, port=listener.getsockname()[1])
    assert rc == 0, out[-3000:]
    assert not _touched(log) and not any(line.startswith("guestfs") for line in log)
    assert saved.read_text() == BROKEN


def test_an_answer_file_already_complete_is_never_touched(tmp_path: Path) -> None:
    fixed = BROKEN.replace('<settings pass="oobeSystem">', f'<settings pass="oobeSystem"><component {LOCALE}/>')
    rc, out, log, saved = _run(tmp_path, answer=fixed)
    assert rc == 0, out[-3000:]
    assert not _touched(log) and "the guest was not touched" in out.replace("\n", " ").lower()
    assert saved.read_text() == fixed


def test_a_guest_whose_setup_never_started_is_left_to_the_boot_step(tmp_path: Path) -> None:
    rc, out, log, _ = _run(tmp_path, blkinfo=EMPTY)
    assert rc == 0, out[-3000:]
    assert not _touched(log) and not any(line.startswith("guestfs") for line in log)


def test_no_saved_answer_file_touches_nothing(tmp_path: Path) -> None:
    rc, out, log, _ = _run(tmp_path, answer=None)
    assert rc == 0, out[-3000:]
    assert not _touched(log)


def test_unreadable_disk_size_and_missing_address_stop_before_anything(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    rc, out, log, _ = _run(tmp_path / "a", blkinfo="error: no such domain")
    assert rc != 0 and "the guest was not touched" in out.replace("\n", " ") and not _touched(log)
    (tmp_path / "b").mkdir()
    rc, out, log, _ = _run(tmp_path / "b", libvirt_guest_windows_ssh_host="")
    assert rc != 0 and "Nothing was changed" in out and not any(line.startswith("virsh") for line in log)


def test_a_disk_libguestfs_cannot_open_stops_the_play_with_its_error(tmp_path: Path) -> None:
    rc, out, log, saved = _run(tmp_path, env={"FAKE_GUESTFS_ERROR": "could not open disk.qcow2: Permission denied"})
    assert rc != 0
    assert "could not open disk.qcow2: Permission denied" in out
    assert not _touched(log)
    assert saved.read_text() == BROKEN


def test_locale_settings_in_another_pass_do_not_count(tmp_path: Path) -> None:
    other = BROKEN.replace('<settings pass="windowsPE">',
                           f'<settings pass="specialize"><component {LOCALE}/></settings>\n  <settings pass="windowsPE">')
    rc, out, _, saved = _run(tmp_path, answer=other)
    assert rc == 0, out[-3000:]
    text = saved.read_text()
    oobe = text[text.index('<settings pass="oobeSystem">'):]
    assert LOCALE in oobe[:oobe.index("</settings>")]


def test_the_byte_order_mark_of_the_saved_file_is_kept(tmp_path: Path) -> None:
    saved = tmp_path / "guest" / "Windows" / "Panther" / "unattend.xml"
    saved.parent.mkdir(parents=True)
    saved.write_bytes(b"\xef\xbb\xbf" + BROKEN.encode())
    rc, out, _, saved = _run(tmp_path, answer=None)
    assert rc == 0, out[-3000:]
    raw = saved.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf") and LOCALE.encode() in raw


def test_a_switched_off_guest_is_left_alone(tmp_path: Path) -> None:
    """Owner 2026-12-18: example-vm had switched itself off (Windows slept), and the repair ran on it and failed the
    play. A guest that is not running is not stuck; it starts on request."""
    rc, out, log, saved = _run(tmp_path, state="shut off")
    assert rc == 0, out[-3000:]
    assert not _touched(log) and not any(line.startswith("guestfs") for line in log)
    assert "not running: nothing to repair" in out.replace("\n", " ")
    assert saved.read_text() == BROKEN
