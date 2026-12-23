# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_network persist: the guest's autostart follows libvirt_network_guest_autostart both ways.

The two autostart tasks of tasks/state/persist.yml run under real Ansible against a stand-in virsh, for every
combination of the setting and of what the guest has. libvirt_guest's connected lifecycle refuses a guest that
starts by itself, so a guest that keeps autostart from an earlier run must lose it when the setting is false.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PERSIST = ROOT / "roles/libvirt_network/tasks/state/persist.yml"
URI = "qemu:///system"
GUEST = "11111111-2222-4333-8444-555555555555"
SET = "Autostart the guest only when requested"
REMOVE = "Remove the guest's autostart when it is not requested"
VIRSH = """#!{python}
import json, os, sys
path = os.environ["FAKE_VIRSH_CALLS"]
calls = json.load(open(path))
calls.append(sys.argv[1:])
json.dump(calls, open(path, "w"))
"""
SUDO = '#!/bin/sh\nwhile [ "$1" != /bin/sh ] && [ $# -gt 1 ]; do shift; done\nexec "$@"\n'


def guest_tasks() -> list[dict]:
    """The real tasks, taken from persist.yml by name."""
    tasks = {task["name"]: task for task in yaml.safe_load(PERSIST.read_text())}
    assert {SET, REMOVE} <= set(tasks), "persist.yml must hold both halves of the guest's autostart"
    return [tasks[SET], tasks[REMOVE]]


def run(tmp_path: Path, requested: bool, has_autostart: bool) -> tuple[int, list[list[str]]]:
    """Run both tasks; return how many tasks changed something and every virsh call."""
    ansible = shutil.which("ansible-playbook")
    assert ansible, "ansible-playbook is a test dependency"
    programs = tmp_path / "bin"
    programs.mkdir()
    calls = tmp_path / "calls.json"
    calls.write_text("[]")
    for name, text in (("virsh", VIRSH.replace("{python}", sys.executable)), ("sudo", SUDO)):
        (programs / name).write_text(text)
        (programs / name).chmod(0o755)
    play = {
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "vars": {
            "ansible_python_interpreter": sys.executable,
            "libvirt_network_uri": URI,
            "libvirt_network_expected_guest_uuid": GUEST,
            "libvirt_network_guest_autostart": requested,
            "libvirt_network_lifecycle": {"guest_autostart": has_autostart},
        },
        "tasks": guest_tasks(),
    }
    (tmp_path / "play.yml").write_text(yaml.safe_dump([play]))
    result = subprocess.run(
        [ansible, "-i", "localhost,", str(tmp_path / "play.yml")],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{programs}:{os.environ['PATH']}",
            "FAKE_VIRSH_CALLS": str(calls),
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "tmp"),
            "ANSIBLE_REMOTE_TEMP": str(tmp_path / "tmp"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_BECOME_EXE": str(programs / "sudo"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1000:]
    changed = re.search(r"localhost\s*:\s*ok=\d+\s+changed=(\d+)", result.stdout)
    assert changed, result.stdout[-1000:]
    return int(changed.group(1)), json.loads(calls.read_text())


@pytest.mark.parametrize(
    ("requested", "has_autostart", "changed", "calls"),
    [
        (True, False, 1, [["-c", URI, "autostart", GUEST]]),
        (True, True, 0, [["-c", URI, "autostart", GUEST]]),
        (False, True, 1, [["-c", URI, "autostart", "--disable", GUEST]]),
        (False, False, 0, []),
    ],
    ids=["set", "already-set", "remove", "nothing-to-remove"],
)
def test_the_guests_autostart_follows_the_setting(tmp_path, requested, has_autostart, changed, calls) -> None:
    assert run(tmp_path, requested, has_autostart) == (changed, calls)
