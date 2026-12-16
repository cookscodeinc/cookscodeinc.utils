# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Render the pxe_windows templates and check what a client machine will receive."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROLE = Path(__file__).resolve().parents[1] / "roles/pxe_windows"
NS = {"u": "urn:schemas-microsoft-com:unattend"}
SHARE_PASSWORD = 'te%st&<pw>'
ADMIN_PASSWORD = 'a<b>&c"d'


def render(name: str, **overrides: object) -> str:
    """Render one role template with the role defaults plus test values."""
    env = Environment(loader=FileSystemLoader(ROLE / "templates"), undefined=StrictUndefined, trim_blocks=True)
    env.filters["regex_replace"] = lambda value, pattern, repl: re.sub(pattern, repl, value)
    env.filters["bool"] = bool
    values = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    values.update(
        ansible_managed="Ansible managed",
        pxe_windows_boot_url="http://pxe.example.test/pxe/",
        pxe_windows_install_share="\\\\pxe.example.test\\install",
        pxe_windows_drivers_share="\\\\pxe.example.test\\drivers",
        pxe_windows_share_user="pxe-reader",
        pxe_windows_share_password=SHARE_PASSWORD,
        pxe_windows_admin_password=ADMIN_PASSWORD,
        pxe_windows_answer_disk=0,
    )
    values.update(overrides)
    return env.get_template(f"{name}.j2").render(**values)


def test_menu_defaults_to_local_disk() -> None:
    """Doing nothing at the menu must never start the install that erases a disk."""
    menu = render("menu.ipxe")
    assert menu.startswith("#!ipxe")
    assert "choose --default local --timeout 10000 target || goto local" in menu
    local = menu.split("\n:local\n", 1)[1].split("\n:", 1)[0]
    assert "exit" in local
    assert "set boot-url http://pxe.example.test/pxe\n" in menu


def test_menu_injects_answer_files_into_winpe() -> None:
    """wimboot must place the WinPE files in X:\\Windows\\System32: one answer file per offered disk by default."""
    menu = render("menu.ipxe")
    for name in ("winpeshl.ini", "start.cmd", *(f"autounattend-{d}.xml" for d in range(8))):
        assert re.search(rf"initrd \$\{{boot-url\}}/{re.escape(name)}\s+Windows/System32/{re.escape(name)}", menu)
    assert "kernel ${win-url}/wimboot" in menu


def test_answer_file_is_valid_and_unattended() -> None:
    """The answer file parses, wipes the chosen disk, installs from I: and keeps the password intact."""
    root = ET.fromstring(render("autounattend.xml", pxe_windows_answer_disk=1))
    disk = root.find(".//u:DiskConfiguration/u:Disk", NS)
    assert disk.findtext("u:DiskID", namespaces=NS) == "1"
    assert disk.findtext("u:WillWipeDisk", namespaces=NS) == "true"
    assert root.findtext(".//u:InstallFrom/u:Path", namespaces=NS) == "I:\\sources\\install.wim"
    assert root.findtext(".//u:InstallTo/u:DiskID", namespaces=NS) == "1"
    account = root.find(".//u:LocalAccount", NS)
    assert account.findtext("u:Group", namespaces=NS) == "Administrators"
    assert account.findtext("u:Password/u:Value", namespaces=NS) == ADMIN_PASSWORD
    assert root.findtext(".//u:HideOnlineAccountScreens", namespaces=NS) == "true"


def test_answer_file_optional_parts() -> None:
    """An empty key leaves ProductKey out; no driver share leaves the driver paths out."""
    xml = render("autounattend.xml", pxe_windows_product_key="", pxe_windows_drivers_share="")
    root = ET.fromstring(xml)
    assert root.find(".//u:ProductKey", NS) is None
    assert root.find(".//u:DriverPaths", NS) is None


def test_start_cmd_maps_shares_and_runs_unattended_setup() -> None:
    """start.cmd escapes % for cmd.exe, waits for install.wim and passes the answer file to setup."""
    cmd = render("start.cmd")
    assert 'net use I: "\\\\pxe.example.test\\install" "te%%st&<pw>" /user:"pxe-reader"' in cmd
    assert 'if not exist "I:\\sources\\install.wim"' in cmd
    assert "drvload" in cmd
    assert "X:\\sources\\setup.exe /unattend:X:\\Windows\\System32\\autounattend-%DISK%.xml" in cmd


def test_start_cmd_guest_and_no_drivers() -> None:
    """Without a share user the shares are mapped as guest; without a driver share no drivers are loaded."""
    cmd = render("start.cmd", pxe_windows_share_user="", pxe_windows_share_password="", pxe_windows_drivers_share="")
    assert '"" /user:guest' in cmd
    assert "drvload" not in cmd and "Z:" not in cmd


@pytest.mark.parametrize(("name", "newline"), [("winpeshl.ini", "\r\n"), ("start.cmd", "\r\n")])
def test_winpe_files_use_crlf(name: str, newline: str) -> None:
    """The task writes WinPE files with CRLF, and each template holds Jinja so Ansible really templates it."""
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    loop = next(t for t in tasks if t.get("loop") and "newline_sequence" in t["ansible.builtin.template"])["loop"]
    assert {"name": name, "newline": newline} in loop
    assert "{" in (ROLE / "templates" / f"{name}.j2").read_text()


def test_secret_tasks_are_not_logged() -> None:
    """Tasks that handle passwords never print them."""
    inputs = yaml.safe_load((ROLE / "tasks/preflight/02_inputs.yml").read_text())
    install = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    assert next(t for t in inputs if "ansible.builtin.assert" in t)["no_log"] is True
    assert next(t for t in install if t.get("loop") and "newline_sequence" in t["ansible.builtin.template"])["no_log"]
    specs = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text())["argument_specs"]["main"]["options"]
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert set(specs) == set(defaults)
    assert specs["pxe_windows_admin_password"]["no_log"] and specs["pxe_windows_share_password"]["no_log"]


def test_disk_to_erase_is_typed_at_a_prompt() -> None:
    """Owner review 2026-12-16: on a machine with several disks, disk 0 may not be the one meant. WinPE lists the
    disks, and setup starts only after one of the offered numbers is typed; Q restarts the machine."""
    cmd = render("start.cmd", pxe_windows_disk_choices=3)
    assert "DANGER" in cmd
    assert "echo list disk> X:\\pxe-list-disk.txt" in cmd and "diskpart /s X:\\pxe-list-disk.txt" in cmd
    assert "set /p DISK=Type the number of the disk to ERASE (0-2), or Q to cancel and restart: " in cmd
    assert 'if /i "%DISK%"=="Q" wpeutil reboot' in cmd
    assert 'for %%d in (0 1 2) do if "%DISK%"=="%%d" set VALID=1' in cmd
    assert cmd.index("goto choose_disk") < cmd.index("setup.exe")
    menu = render("menu.ipxe", pxe_windows_disk_choices=3)
    assert [line.split()[1] for line in menu.splitlines() if "autounattend" in line and line.startswith("initrd")] == [
        "${boot-url}/autounattend-0.xml", "${boot-url}/autounattend-1.xml", "${boot-url}/autounattend-2.xml"]


def test_fixed_disk_when_the_prompt_is_turned_off() -> None:
    """For a future hands-off lab mode: no prompt, one answer file for pxe_windows_disk_id."""
    cmd = render("start.cmd", pxe_windows_confirm_disk=False, pxe_windows_disk_id=2)
    assert "set /p DISK" not in cmd
    assert cmd.rstrip().endswith("X:\\sources\\setup.exe /unattend:X:\\Windows\\System32\\autounattend.xml")
    menu = render("menu.ipxe", pxe_windows_confirm_disk=False, pxe_windows_disk_id=2)
    assert "initrd ${boot-url}/autounattend.xml" in menu and "autounattend-0.xml" not in menu
    assert "ERASES DISK 2" in menu


def test_install_writes_one_answer_file_per_offered_disk() -> None:
    tasks = {t["name"]: t for t in yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())}
    answers = tasks["Write the answer files"]
    assert answers["loop_control"]["loop_var"] == "pxe_windows_answer_disk"
    assert "range(pxe_windows_disk_choices | int)" in answers["loop"]
    assert answers["no_log"] is True and answers["ansible.builtin.template"]["mode"] == "0640"
    assert "Remove answer files the current setting does not use" in tasks


def test_admin_password_is_temporary() -> None:
    """Owner review 2026-12-16: the password crosses the network, so Windows requires a new one at first sign-in."""
    root = ET.fromstring(render("autounattend.xml"))
    logon = root.find(".//u:AutoLogon", NS)
    assert logon.findtext("u:LogonCount", namespaces=NS) == "1"
    commands = [c.findtext("u:CommandLine", namespaces=NS) for c in root.findall(".//u:SynchronousCommand", NS)]
    assert commands[0] == 'cmd /c net user "admin" /logonpasswordchg:yes'
    assert "DefaultPassword" in commands[1]
    assert commands[2] == "shutdown /l"
    off = ET.fromstring(render("autounattend.xml", pxe_windows_admin_password_change=False))
    assert off.find(".//u:AutoLogon", NS) is None and off.find(".//u:FirstLogonCommands", NS) is None
