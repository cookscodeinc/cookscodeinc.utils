# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_guest's reinstall of a Windows guest from scratch, run end to end through ansible-playbook.

virsh, qemu-img and xorriso are stand-ins that record every call; virsh keeps the guest's state in a file. The owner's
example-vm (2026-12-17) was stuck in out-of-box setup on a disk the host could not read; he chose to reinstall it.
"""

import hashlib
import socket
from pathlib import Path

from disk_standins import executable, run

UUID = "0b5e8c1a-7d2f-4c3e-9a6b-1f2e3d4c5b6a"
VIRSH = f"""#!/bin/sh
echo "virsh $*" >> "$FAKE_LOG"
case "$3" in
  domuuid) echo "${{FAKE_UUID:-{UUID}}}" ;;
  domstate) cat "$FAKE_STATE" ;;
  destroy) echo "shut off" > "$FAKE_STATE" ;;
esac
"""
QEMU_IMG = """#!/bin/sh
echo "qemu-img $*" >> "$FAKE_LOG"
[ "$1" = create ] && echo blank > "$4"
exit 0
"""
XORRISO = """#!/bin/sh
echo "xorriso $*" >> "$FAKE_LOG"
while [ $# -gt 0 ]; do [ "$1" = -o ] && echo iso > "$2"; shift; done
"""
MSI = b"pinned OpenSSH installer"
ROOT_KEY = "ssh-ed25519 " + "A" * 68
AGENT_KEY = "ssh-ed25519 " + "B" * 68 + " agent@example-vm"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run(tmp: Path, *, port: int | None = None, env: dict | None = None, state: str = "running",
         **settings) -> tuple[int, str, list[str]]:
    (tmp / "bin").mkdir(exist_ok=True)
    executable(tmp / "bin" / "virsh", VIRSH)
    executable(tmp / "bin" / "qemu-img", QEMU_IMG)
    executable(tmp / "bin" / "xorriso", XORRISO)
    guest = tmp / "guest"
    (guest / "unattend").mkdir(parents=True, exist_ok=True)
    (guest / "disk.qcow2").write_text("old Windows")
    (guest / "unattend.iso").write_text("old answer file ISO")
    (guest / "unattend" / "autounattend.xml").write_text("old answer file")
    (tmp / "openssh.msi").write_bytes(MSI)
    (tmp / "state").write_text(state + "\n")
    variables = {
        "libvirt_guest_uri": "qemu:///system",
        "libvirt_guest_name": "example-vm",
        "libvirt_guest_directory": str(guest),
        "libvirt_guest_disk_gib": 80,
        "libvirt_guest_expected_uuid": UUID,
        "libvirt_guest_windows_reinstall_approved": True,
        "libvirt_guest_windows_prevent_device_encryption": True,
        "libvirt_guest_windows_ssh_host": "127.0.0.1",
        "libvirt_guest_windows_ssh_port": port or _free_port(),
        "libvirt_guest_windows_ssh_probe_seconds": 1,
        "libvirt_guest_windows_admin_password": "S3cret<&>pass!",
        "libvirt_guest_windows_proxy": "http://192.168.100.113:3128",
        "libvirt_guest_windows_image_name": "Windows 11 Enterprise Evaluation",
        "libvirt_guest_windows_product_key": "",
        "libvirt_guest_windows_openssh_msi": str(tmp / "openssh.msi"),
        "libvirt_guest_windows_openssh_msi_sha256": hashlib.sha256(MSI).hexdigest(),
        "libvirt_guest_ssh_public_key": ROOT_KEY,
        "libvirt_network_verified": {
            "mac": "52:54:00:00:00:ab",
            "addresses": {"host": "192.168.100.113", "guest": "192.168.100.114", "prefix": 28},
        },
        **settings,
    }
    return run(tmp, "libvirt_guest", "state/windows_reinstall.yml", variables,
               env_extra={"FAKE_STATE": str(tmp / "state"), **(env or {})})


def _untouched(tmp: Path, log: list[str]) -> bool:
    guest = tmp / "guest"
    return (
        (guest / "disk.qcow2").read_text() == "old Windows"
        and (guest / "unattend.iso").read_text() == "old answer file ISO"
        and not any(word in line for line in log for word in (" destroy ", "qemu-img", "xorriso"))
    )


def test_a_stuck_guest_is_powered_off_and_given_a_blank_disk_and_new_answer_file(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path)
    assert rc == 0, out[-3000:]
    guest = tmp_path / "guest"
    calls = [line.split()[3] for line in log if line.startswith("virsh") and len(line.split()) > 3]
    assert calls.index("destroy") < next(i for i, line in enumerate(log) if line.startswith("qemu-img"))
    assert f"qemu-img create -f qcow2 {guest}/disk.qcow2 80G" in log
    assert (guest / "disk.qcow2").read_text() == "blank\n"
    assert (guest / "unattend.iso").read_text() == "iso\n"
    answer = (guest / "unattend" / "autounattend.xml").read_text()
    assert "<PreventDeviceEncryption>true</PreventDeviceEncryption>" in answer
    assert 'name="Microsoft-Windows-International-Core"' in answer
    assert (guest / "unattend" / "openssh.msi").read_bytes() == MSI
    keys = (guest / "unattend" / "authorized_keys").read_text()
    assert keys == ROOT_KEY + "\n", "only the root key unless extra keys are given"
    assert "start" not in calls, "the guest is left off; windows_installer_boot.yml boots Setup"


def test_nothing_happens_without_approval(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path, libvirt_guest_windows_reinstall_approved=False)
    assert rc != 0 and "Nothing was changed" in out
    assert _untouched(tmp_path, log)


def test_another_guest_by_the_same_name_is_never_reinstalled(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path, env={"FAKE_UUID": "ffffffff-7d2f-4c3e-9a6b-1f2e3d4c5b6a"})
    assert rc != 0 and "not the expected" in out
    assert _untouched(tmp_path, log)


def test_a_guest_that_answers_ssh_is_never_reinstalled(tmp_path: Path) -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        rc, out, log = _run(tmp_path, port=listener.getsockname()[1])
    assert rc != 0 and "never reinstalled" in out
    assert _untouched(tmp_path, log)


def test_a_guest_already_off_is_not_powered_off_again(tmp_path: Path) -> None:
    rc, out, log = _run(tmp_path, state="shut off")
    assert rc == 0, out[-3000:]
    assert not any(" destroy " in line for line in log)
    assert (tmp_path / "guest" / "disk.qcow2").read_text() == "blank\n"


def test_extra_keys_go_on_the_answer_file_iso_at_install(tmp_path: Path) -> None:
    """Owner 2026-12-18: the SSH session could not write administrators_authorized_keys ("Access ... is denied"), so the
    agents' own key is written at install, beside the root key, by the elevated first logon."""
    rc, out, _ = _run(tmp_path, libvirt_guest_windows_extra_public_keys=[AGENT_KEY])
    assert rc == 0, out[-3000:]
    keys = (tmp_path / "guest" / "unattend" / "authorized_keys").read_text()
    assert keys == ROOT_KEY + "\n" + AGENT_KEY + "\n"


def test_an_extra_entry_that_is_not_one_key_is_refused(tmp_path: Path) -> None:
    rc, out, _ = _run(tmp_path, libvirt_guest_windows_extra_public_keys=[ROOT_KEY + "\n" + AGENT_KEY])
    assert rc != 0 and "must be a list of ssh-ed25519 public keys" in out
