# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_guest on a network its caller prepared, and that nothing changes for every other guest."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined

ROLE = Path(__file__).resolve().parents[1] / "roles/libvirt_guest"
UUID = "11111111-2222-4333-8444-555555555555"
ED25519 = "ssh-ed25519 " + "A" * 68
GUARDED = {"libvirt_guest_ssh_public_key": ED25519, "libvirt_guest_image_path": "/var/lib/libvirt/images/x.img",
           "libvirt_guest_image_sha256": "0" * 64}  # fmt: skip
CALLER = GUARDED | {
    "libvirt_guest_network_from_caller": True,
    "libvirt_guest_name": "web-1",
    "libvirt_guest_name_prefix": "",
    "libvirt_guest_network": "vms-web-1",
    "libvirt_guest_uuid": UUID,
    "libvirt_guest_user": "ubuntu",
    "libvirt_guest_mac": "52:54:00:00:00:0a",
    "libvirt_guest_address": "192.0.2.11/24",
    "libvirt_guest_gateway": "192.0.2.1",
    "libvirt_guest_name_servers": ["198.51.100.53"],
}


def checked(tmp_path: Path, settings: dict) -> subprocess.CompletedProcess[str]:
    """The role's own first two checks, with its defaults and variables."""
    tasks = yaml.safe_load(
        (ROLE / "tasks/preflight/02_inputs.yml").read_text(encoding="utf-8")
    )[:2]
    assert all("ansible.builtin.assert" in task for task in tasks)
    facts = {"ansible_facts": {"os_family": "Debian", "architecture": "x86_64"}}
    play = {
        "hosts": "localhost",
        "gather_facts": False,
        "vars_files": [str(ROLE / "defaults/main.yml"), str(ROLE / "vars/main.yml")],
        "tasks": [{"ansible.builtin.set_fact": facts}, *tasks],
    }
    (tmp_path / "play.yml").write_text(yaml.safe_dump([play]), encoding="utf-8")
    argv = [
        str(Path(sys.executable).parent / "ansible-playbook"),
        "-i",
        "localhost,",
        "-c",
        "local",
    ]
    argv += [str(tmp_path / "play.yml"), "-e", json.dumps(settings)]
    env = dict(os.environ, ANSIBLE_LOCAL_TEMP=str(tmp_path / "tmp"), LC_ALL="C.UTF-8")
    return subprocess.run(argv, capture_output=True, text=True, check=False, env=env)


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {
            "libvirt_guest_ubuntu_version": "26.04",
            "libvirt_guest_memory_mib": 1024,
            "libvirt_guest_disk_gib": 5,
        },
        {"libvirt_guest_ssh_public_key": "ssh-rsa AAAAB3Nza somebody@somewhere"},
        {"libvirt_guest_vcpus": 16, "libvirt_guest_max_vcpus": 16},
        {
            "libvirt_guest_gateway": "",
            "libvirt_guest_name_servers": [],
            "libvirt_guest_proxy": "http://192.0.2.1:3128",
        },
    ],
)
def test_a_guest_on_a_network_of_the_caller_is_accepted(
    tmp_path: Path, changes: dict
) -> None:
    done = checked(tmp_path, CALLER | changes)
    assert done.returncode == 0, done.stdout[-2000:]


@pytest.mark.parametrize(
    "settings",
    [
        # Without the choice every limit of before holds, and the caller's own settings are refused.
        GUARDED | {"libvirt_guest_name": "web-1"},
        GUARDED | {"libvirt_guest_network": "vms-web-1"},
        GUARDED | {"libvirt_guest_ssh_public_key": "ssh-rsa AAAAB3Nza"},
        GUARDED | {"libvirt_guest_memory_mib": 1024},
        GUARDED | {"libvirt_guest_disk_gib": 8},
        GUARDED | {"libvirt_guest_vcpus": 9},
        GUARDED | {"libvirt_guest_ubuntu_version": "26.04"},
        GUARDED | {"libvirt_guest_gateway": "192.0.2.1"},
        GUARDED | {"libvirt_guest_proxy": "http://192.0.2.1:3128"},
        CALLER | {"libvirt_guest_proxy": "192.0.2.1:3128"},
        CALLER | {"libvirt_guest_proxy": 'http://192.0.2.1:3128"; x "'},
        CALLER | {"libvirt_guest_gateway": "nowhere"},
        # With it, all of them are needed.
        CALLER | {"libvirt_guest_mac": ""},
        CALLER | {"libvirt_guest_address": "192.0.2.11"},
        CALLER | {"libvirt_guest_uuid": ""},
        CALLER | {"libvirt_guest_network": ""},
        CALLER | {"libvirt_guest_user": "root"},
        CALLER | {"libvirt_guest_vcpus": 9},
        CALLER | {"libvirt_guest_ssh_public_key": "ssh-rsa AAAA\nssh-rsa BBBB"},
    ],
)
def test_everything_else_is_refused(tmp_path: Path, settings: dict) -> None:
    done = checked(tmp_path, settings)
    assert done.returncode == 2 and "failed=1" in done.stdout, done.stdout[-2000:]


def test_the_guarded_guest_itself_still_passes(tmp_path: Path) -> None:
    done = checked(tmp_path, GUARDED)
    assert done.returncode == 0, done.stdout[-2000:]


def rendered(name: str, **settings: object) -> str:
    env = Environment(
        loader=FileSystemLoader(ROLE / "templates"),
        undefined=StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["to_json"] = json.dumps
    return env.get_template(name).render(settings)


def test_the_first_boot_files_of_a_guarded_guest_are_those_of_before() -> None:
    verified = {
        "mac": "52:54:00:00:00:01",
        "addresses": {"guest": "192.0.2.34", "prefix": 28},
    }
    network = rendered(
        "network-config.yml.j2",
        libvirt_guest_network_from_caller=False,
        libvirt_network_verified=verified,
    )
    assert network == (
        "version: 2\nethernets:\n  fixture:\n    match:\n"
        '      macaddress: "52:54:00:00:00:01"\n'
        "    dhcp4: false\n    dhcp6: false\n    accept-ra: false\n    link-local: []\n    addresses:\n"
        '      - "192.0.2.34/28"\n'
    )
    user = rendered("user-data.yml.j2", libvirt_guest_network_from_caller=False, libvirt_guest_user="fixture-admin",
                    libvirt_guest_ssh_public_key=ED25519)  # fmt: skip
    assert (
        user.startswith(
            "#cloud-config\nusers:\n  - name: fixture-admin\n    shell: /bin/bash\n"
        )
        and "hostname" not in user
    )


def test_the_first_boot_files_on_a_network_of_the_caller() -> None:
    network = yaml.safe_load(rendered("network-config.yml.j2", **CALLER))["ethernets"][
        "main"
    ]
    assert network["match"] == {"macaddress": "52:54:00:00:00:0a"} and network[
        "addresses"
    ] == ["192.0.2.11/24"]
    assert network["routes"] == [{"to": "0.0.0.0/0", "via": "192.0.2.1"}]
    assert (
        network["nameservers"] == {"addresses": ["198.51.100.53"]}
        and network["dhcp4"] is False
    )
    user = yaml.safe_load(rendered("user-data.yml.j2", **CALLER))
    assert (
        user["hostname"] == "web-1"
        and user["users"][0]["name"] == "ubuntu"
        and user["ssh_pwauth"] is False
    )


def test_a_guest_whose_only_way_out_is_a_proxy_gets_it_at_its_first_start() -> None:
    way = {
        "libvirt_guest_gateway": "",
        "libvirt_guest_name_servers": [],
        "libvirt_guest_proxy": "http://192.0.2.1:3128",
    }
    card = yaml.safe_load(rendered("network-config.yml.j2", **CALLER | way))[
        "ethernets"
    ]["main"]
    assert card["addresses"] == ["192.0.2.11/24"] and not {
        "routes",
        "nameservers",
    } & set(card)
    apt, environment = yaml.safe_load(rendered("user-data.yml.j2", **CALLER | way))[
        "write_files"
    ]
    assert apt["path"].startswith("/etc/apt/apt.conf.d/") and apt[
        "content"
    ].splitlines() == [
        'Acquire::http::Proxy "http://192.0.2.1:3128";',
        'Acquire::https::Proxy "http://192.0.2.1:3128";',
    ]
    # Ubuntu's own line, PATH, stays: this is written behind it.
    assert environment["path"] == "/etc/environment" and environment["append"] is True
    lines = dict(line.split("=", 1) for line in environment["content"].splitlines())
    assert {
        name: lines[name]
        for name in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY")
    } == dict.fromkeys(
        ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"),
        '"http://192.0.2.1:3128"',
    )
    assert "write_files" not in yaml.safe_load(rendered("user-data.yml.j2", **CALLER))


def test_the_lock_comes_first_and_the_mark_before_the_disk() -> None:
    names = [
        task["name"]
        for task in yaml.safe_load(
            (ROLE / "tasks/state/install.yml").read_text(encoding="utf-8")
        )
    ]
    assert names[:4] == [
        "Require the host's lifecycle lock before the guest is made",
        "Reserve the dedicated guest directory",
        "Mark the folder with the guest's UUID",
        "Create standalone guest disk from the verified image",
    ]


def test_a_removal_asks_for_the_lock_once_more_before_the_first_file_goes() -> None:
    tasks = yaml.safe_load(
        (ROLE / "tasks/state/connected_teardown.yml").read_text(encoding="utf-8")
    )
    names = [
        task["name"]
        for task in next(task["block"] for task in tasks if "block" in task)
    ]
    again = names.index("Require the lock once more before the first file is deleted")
    assert names.index("Shut the guest down cleanly") < again
    assert names[again + 1] == "Delete the guest's disk and first-boot files"
