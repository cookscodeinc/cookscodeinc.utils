# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_guest's Windows Setup boot check, run end to end through ansible-playbook.

virsh is a stand-in that prints real `virsh domblkinfo` output and records every call. The owner's run on
2026-12-17 crashed in this file ("regex_search ... 'NoneType' object has no attribute 'group'") because the pattern
inside a folded block kept doubled backslashes; the old tests only read the YAML. These run it.
"""

from pathlib import Path

from disk_standins import executable, run

VIRSH = """#!/bin/sh
echo "virsh $*" >> "$FAKE_LOG"
case "$3" in
  domblkinfo) printf '%b\\n' "$FAKE_BLKINFO" ;;
  domstate) echo "$FAKE_STATE" ;;
esac
"""
EMPTY = "Capacity:       68719476736\\nAllocation:     200704\\nPhysical:       196928"
INSTALLED = "Capacity:       68719476736\\nAllocation:     21474836480\\nPhysical:       21474836480"
SETTINGS = {
    "libvirt_guest_uri": "qemu:///system",
    "libvirt_guest_name": "example-vm",
    "libvirt_guest_disk": "/var/lib/libvirt/images/example-vm.qcow2",
    "libvirt_guest_windows_unstarted_bytes": 268435456,
    "libvirt_guest_windows_boot_keys": 2,
    "libvirt_guest_windows_just_created": False,
}


def _run(tmp: Path, blkinfo: str, state: str = "running") -> tuple[int, str, list[str]]:
    (tmp / "bin").mkdir(exist_ok=True)
    executable(tmp / "bin" / "virsh", VIRSH)
    return run(
        tmp,
        "libvirt_guest",
        "state/windows_installer_boot.yml",
        SETTINGS,
        env_extra={"FAKE_BLKINFO": blkinfo, "FAKE_STATE": state},
    )


def test_an_empty_running_guest_is_reset_and_the_prompt_answered(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path, EMPTY)
    assert rc == 0, out[-3000:]
    assert "virsh --connect qemu:///system reset example-vm" in log
    assert log.count("virsh --connect qemu:///system send-key example-vm KEY_ENTER") == 2


def test_an_empty_stopped_guest_is_started(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path, EMPTY, state="shut off")
    assert rc == 0, out[-3000:]
    assert "virsh --connect qemu:///system start example-vm" in log
    assert not any(" reset " in line for line in log)


def test_a_guest_with_windows_installed_is_never_touched(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path, INSTALLED)
    assert rc == 0, out[-3000:]
    assert not any(word in line for line in log for word in (" reset ", " start ", " send-key "))


def test_unreadable_output_stops_the_run_and_touches_nothing(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path, "error: something unexpected")
    assert rc != 0
    assert "Could not read" in out and "the guest was not touched" in out
    assert not any(word in line for line in log for word in (" reset ", " start ", " send-key "))
