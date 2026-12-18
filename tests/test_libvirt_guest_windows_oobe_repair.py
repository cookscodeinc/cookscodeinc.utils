# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_guest's out-of-box repair of a Windows guest, run end to end through ansible-playbook.

virsh and guestfish are stand-ins: virsh keeps the guest's state in a file and records every call; guestfish serves a
folder as the guest's C: drive (case-insensitive paths, like NTFS under guestfish -i). The owner's example-vm
(2026-12-17) installed Windows and then waited at "Is this the right country or region?" forever.
"""

import socket
from pathlib import Path

from disk_standins import executable, run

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
GUESTFISH = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
open(os.environ["FAKE_LOG"], "a").write("guestfish " + " ".join(args) + "\\n")
root = os.environ["FAKE_GUEST"]
cmd = args[args.index("-i") + 1:]
def real(path):
    here = root
    for part in [p for p in path.split("/") if p]:
        names = {n.lower(): n for n in os.listdir(here)} if os.path.isdir(here) else {}
        if part.lower() not in names:
            sys.exit("libguestfs: error: no such file")
        here = os.path.join(here, names[part.lower()])
    return here
if cmd[0] == "case-sensitive-path":
    print("/" + os.path.relpath(real(cmd[1]), root))
elif cmd[0] == "cat":
    sys.stdout.write(open(real(cmd[1])).read())
elif cmd[0] == "upload":
    assert "--rw" in args
    open(real(cmd[2]), "w").write(open(cmd[1]).read())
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


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(tmp: Path, *, blkinfo: str = INSTALLED, answer: str | None = BROKEN, port: int | None = None,
         env: dict | None = None, **settings) -> tuple[int, str, list[str], Path]:
    (tmp / "bin").mkdir(exist_ok=True)
    executable(tmp / "bin" / "virsh", VIRSH)
    executable(tmp / "bin" / "guestfish", GUESTFISH)
    panther = tmp / "guest" / "Windows" / "Panther"
    panther.mkdir(parents=True, exist_ok=True)
    if answer is not None:
        (panther / "unattend.xml").write_text(answer)
    (tmp / "state").write_text("running\n")
    variables = {
        "libvirt_guest_uri": "qemu:///system",
        "libvirt_guest_name": "example-vm",
        "libvirt_guest_disk": "/var/lib/libvirt/images/example-vm/disk.qcow2",
        "libvirt_guest_windows_unstarted_bytes": 268435456,
        "libvirt_guest_windows_ssh_host": "127.0.0.1",
        "libvirt_guest_windows_ssh_port": port or _free_port(),
        "libvirt_guest_windows_ssh_probe_seconds": 1,
        "libvirt_guest_windows_shutdown_seconds": 5,
        "libvirt_guest_windows_repair_install_tools": False,
        **settings,
    }
    rc, out, log = run(tmp, "libvirt_guest", "state/windows_oobe_repair.yml", variables,
                       env_extra={"FAKE_BLKINFO": blkinfo, "FAKE_STATE": str(tmp / "state"),
                                  "FAKE_GUEST": str(tmp / "guest"), **(env or {})})
    return rc, out, log, panther / "unattend.xml"


def _touched(log: list[str]) -> bool:
    return any(w in line for line in log for w in (" shutdown ", " destroy ", " start ", " --rw "))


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
    upload = next(i for i, line in enumerate(log) if " upload " in line)
    assert upload < next(i for i, line in enumerate(log) if " start " in line)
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
    assert not _touched(log) and not any(line.startswith("guestfish") for line in log)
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
    assert not _touched(log) and not any(line.startswith("guestfish") for line in log)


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
