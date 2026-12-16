# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Windows guests of roles/libvirt_guest: inputs, the Ubuntu path left as it was, the virt-install boundary, the
unattended answer file and the first-logon script."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml
from jinja2 import Environment, StrictUndefined
from markupsafe import escape

ROLE = Path(__file__).resolve().parents[1] / "roles/libvirt_guest"
NS = {"u": "urn:schemas-microsoft-com:unattend"}
VARS = {
    "ansible_managed": "managed",
    "libvirt_guest_name": "example-vm",
    "libvirt_guest_windows_admin_password": "S3cret<&>pass!",
    "libvirt_guest_windows_proxy": "http://192.0.2.113:3128",
    "libvirt_guest_windows_image_name": "Windows 11 Pro",
    "libvirt_guest_windows_product_key": "VK7JG-NPHTM-C97JM-9MPGT-3V66T",
    "libvirt_network_verified": {
        "mac": "52:54:00:00:00:72",
        "addresses": {
            "host": "192.0.2.113",
            "guest": "192.0.2.114",
            "prefix": 28,
        },
    },
}


def load(relative: str) -> Any:
    return yaml.safe_load((ROLE / relative).read_text(encoding="utf-8"))


def render(name: str, **extra: Any) -> str:
    env = Environment(undefined=StrictUndefined, autoescape=False)
    env.filters["e"] = lambda value: str(escape(value))
    env.filters["regex_replace"] = lambda value, pattern, repl="": re.sub(
        pattern, repl, value
    )
    return env.from_string(
        (ROLE / "templates" / name).read_text(encoding="utf-8")
    ).render(**{**VARS, **extra})


def test_inputs_are_declared_with_safe_defaults() -> None:
    defaults = load("defaults/main.yml")
    options = load("meta/argument_specs.yml")["argument_specs"]["main"]["options"]
    names = (
        "libvirt_guest_os",
        "libvirt_guest_install_isos",
        "libvirt_guest_windows_admin_password",
        "libvirt_guest_windows_openssh_msi",
        "libvirt_guest_windows_openssh_msi_sha256",
        "libvirt_guest_windows_proxy",
        "libvirt_guest_windows_image_name",
        "libvirt_guest_windows_product_key",
    )
    for name in names:
        assert options[name]["default"] == defaults[name]
    assert defaults["libvirt_guest_os"] == "ubuntu", "existing guests stay Ubuntu"
    assert options["libvirt_guest_windows_admin_password"]["no_log"] is True


def test_ubuntu_creation_is_unchanged_and_windows_has_its_own_path() -> None:
    main = load("tasks/main.yml")
    ubuntu = next(
        t for t in main if t.get("ansible.builtin.include_tasks") == "state/install.yml"
    )
    windows = next(
        t
        for t in main
        if t.get("ansible.builtin.include_tasks") == "state/install_windows.yml"
    )
    assert 'libvirt_guest_os == "ubuntu"' in ubuntu["when"]
    assert 'libvirt_guest_os == "windows"' in windows["when"]
    assert "libvirt_guest_create_approved | bool" in windows["when"]
    validate = load("tasks/configure/00_validate.yml")
    ubuntu_only = [
        t for t in validate if t.get("when") == 'libvirt_guest_os == "ubuntu"'
    ]
    assert {t["name"] for t in ubuntu_only} >= {
        "Inspect source image and verify its digest",
        "Require an unchanged trusted image",
        "Check cloud initialization support",
    }


def test_windows_inputs_are_checked_before_anything_is_created() -> None:
    checks = load("tasks/configure/02_windows.yml")
    first = checks[0]
    assert first["no_log"] is True
    rules = " ".join(first["ansible.builtin.assert"]["that"])
    for rule in (
        "libvirt_guest_network | length > 0",
        "length <= 15",
        "install_isos | length == 2",
        "length >= 12",
    ):
        assert rule in rules
    text = (ROLE / "tasks/configure/02_windows.yml").read_text(encoding="utf-8")
    assert (
        "libvirt_guest_windows_openssh_msi_sha256" in text
        and "swtpm" in text
        and "secboot" in text
    )


def test_virt_install_boundary() -> None:
    tasks = load("tasks/state/install_windows.yml")
    create = next(
        t
        for t in tasks
        if "virt-install" in t.get("ansible.builtin.command", {}).get("argv", [])
    )
    argv = create["ansible.builtin.command"]["argv"]
    joined = " ".join(argv)
    assert "--osinfo win11" in joined
    assert "secure-boot" in joined and "backend.type=emulator" in joined
    assert "spice,listen=127.0.0.1" in joined
    assert (
        "network={{ libvirt_guest_network }}" in joined
        and "mac={{ libvirt_network_verified.mac }}" in joined
    )
    for forbidden in (
        "--filesystem",
        "--hostdev",
        "--host-device",
        "--redirdev",
        "--import",
        "--cloud-init",
    ):
        assert forbidden not in argv
    secrets = [
        t
        for t in tasks
        if t.get("ansible.builtin.template", {}).get("src") == "autounattend.xml.j2"
    ]
    assert secrets and secrets[0]["no_log"] is True


def test_answer_file_is_valid_and_static() -> None:
    root = ET.fromstring(render("autounattend.xml.j2"))
    interface = root.find(".//u:Interface", NS)
    assert interface.find("u:Identifier", NS).text == "52-54-00-AC-00-72"
    assert interface.find(".//u:IpAddress", NS).text == "192.0.2.114/28"
    assert (
        root.find(".//u:Routes", NS) is None
    ), "no default route: updates go through the proxy only"
    assert root.find(".//u:ComputerName", NS).text == "example-vm"
    assert root.find(".//u:AdministratorPassword/u:Value", NS).text == "S3cret<&>pass!"
    assert "setup.ps1" in root.find(".//u:FirstLogonCommands//u:CommandLine", NS).text


def test_first_logon_installs_openssh_and_sets_the_proxy() -> None:
    script = render("setup.ps1.j2")
    assert "openssh.msi" in script and "administrators_authorized_keys" in script
    assert 'proxy-server="192.0.2.113:3128"' in script
    assert "Set-MpPreference -ProxyServer 'http://192.0.2.113:3128'" in script
    assert "winhttp" not in render("setup.ps1.j2", libvirt_guest_windows_proxy="")


def test_edition_and_key_are_settings_and_evaluation_media_take_no_key() -> None:
    pro = ET.fromstring(render("autounattend.xml.j2"))
    assert pro.find(".//u:InstallFrom//u:Value", NS).text == "Windows 11 Pro"
    assert pro.find(".//u:ProductKey/u:Key", NS).text == "VK7JG-NPHTM-C97JM-9MPGT-3V66T"
    evaluation = ET.fromstring(
        render(
            "autounattend.xml.j2",
            libvirt_guest_windows_image_name="Windows 11 Enterprise Evaluation",
            libvirt_guest_windows_product_key="",
        )
    )
    value = evaluation.find(".//u:InstallFrom//u:Value", NS).text
    assert value == "Windows 11 Enterprise Evaluation"
    assert evaluation.find(".//u:ProductKey", NS) is None


def test_isos_are_attached_in_place_and_copies_checked_by_sha256() -> None:
    """The installation ISOs are attached from libvirt_guest_install_isos without relabelling, never copied into the
    guest directory (decided, option B: saves a second multi-GB copy). Files that are copied (the OpenSSH
    installer) are read back by SHA-256, because copy's checksum parameter is SHA-1 only."""
    tasks = load("tasks/state/install_windows.yml")
    copies = [t for t in tasks if "ansible.builtin.copy" in t]
    assert all("checksum" not in t["ansible.builtin.copy"] for t in copies)
    assert not any(".iso" in str(t["ansible.builtin.copy"].get("dest", "")) for t in copies)
    reads = [t for t in tasks if "ansible.builtin.stat" in t]
    assert reads and all(t["ansible.builtin.stat"].get("checksum_algorithm") == "sha256" for t in reads)
    create = next(t for t in tasks if "virt-install" in t.get("ansible.builtin.command", {}).get("argv", []))
    argv = create["ansible.builtin.command"]["argv"]
    for index in (0, 1):
        disk = next(a for a in argv if a.startswith(f"path={{{{ libvirt_guest_install_isos[{index}] }}}}"))
        assert "readonly=on" in disk and "seclabel.relabel=no" in disk
