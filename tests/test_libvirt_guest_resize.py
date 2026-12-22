# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_guest, entry point resize: the programs and the tasks, run for real against a fake virsh and systemctl."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/libvirt_guest"
RESIZE = ROLE / "files/resize_guest.py"
DRAIN = ROLE / "files/drain_guest.py"
UUID = "11111111-2222-4333-8444-555555555555"
HOST_UUID = "99999999-2222-4333-8444-555555555555"
XML = f"""<domain type='kvm'>
  <name>agent-example</name>
  <uuid>{UUID}</uuid>
  <metadata><x:y xmlns:x="http://example.invalid/x"/></metadata>
  <memory unit='KiB'>2097152</memory>
  <currentMemory unit='KiB'>2097152</currentMemory>
  <vcpu placement='static'>2</vcpu>
  <cpu mode='host-passthrough'><topology sockets='1' dies='1' cores='2' threads='1'/></cpu>
  <on_reboot>destroy</on_reboot>
</domain>
"""
VIRSH = """#!{python}
import json, os, re, sys
path = os.environ["FAKE_STATE"]
state = json.load(open(path))
args = sys.argv[3:]
state["calls"].append(args)
def end(text="", code=0):
    json.dump(state, open(path, "w"))
    print(text)
    sys.exit(code)
command = args[0]
if command == "capabilities": end("<capabilities><host><uuid>{host}</uuid></host></capabilities>")
if command == "domuuid": end(state["uuid"] + "\\n")
if command == "domstate": end(state["state"] + "\\n")
if command == "dominfo": end("Managed save:   " + state["saved"])
if command == "dumpxml": end(state["xml"])
if command == "shutdown":
    if state["obeys"]: state["state"] = "shut off"
    end()
if command == "define":
    state["xml"] = sys.stdin.read().rstrip("\\n") + "\\n"
    end()
if command == "start":
    if state["max_vcpus"] < int(re.search(r"<vcpu[^>]*>(\\d+)<", state["xml"]).group(1)): end("no start", 1)
    state["state"] = "running"
    end()
end("unknown " + command, 1)
"""
SYSTEMCTL = """#!{python}
import json, os, sys
path = os.environ["FAKE_STATE"]
state = json.load(open(path))
state["calls"].append(["systemctl", *sys.argv[1:]])
json.dump(state, open(path, "w"))
if "show" in sys.argv: print("LoadState=loaded\\nActiveState=inactive\\nSubState=dead\\nUnitFileState=disabled")
"""


@pytest.fixture
def host(tmp_path, monkeypatch):
    return Host(tmp_path, monkeypatch)


class Host:
    def __init__(self, tmp_path, monkeypatch):
        self.dir = tmp_path
        self.path = tmp_path / "state.json"
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        for name, text in (("virsh", VIRSH), ("systemctl", SYSTEMCTL)):
            program = self.bin / name
            program.write_text(text.replace("{python}", sys.executable).replace("{host}", HOST_UUID))
            program.chmod(0o755)
        monkeypatch.setenv("PATH", f"{self.bin}:{os.environ['PATH']}")
        monkeypatch.setenv("FAKE_STATE", str(self.path))
        self.set(
            xml=XML,
            uuid=UUID,
            state="running",
            saved="no",
            obeys=True,
            max_vcpus=64,
            calls=[],
        )

    def get(self):
        return json.loads(self.path.read_text())

    def set(self, **values):
        state = self.get() if self.path.exists() else {}
        self.path.write_text(json.dumps({**state, **values}))

    def commands(self):
        return [call[0] for call in self.get()["calls"]]

    def resize(self, action="apply", **values):
        want = {
            "uri": "qemu:///system",
            "name": "agent-example",
            "uuid": UUID,
            "host_uuid": HOST_UUID,
            "vcpus": 1,
            "memory_mib": 1024,
            "reserve_mib": 0,
            "shutdown_timeout": 1,
            "start": False,
            "lock": str(self.dir / "lock/host.lock"),
            **values,
        }
        return subprocess.run(
            [sys.executable, "-I", str(RESIZE), action, json.dumps(want)],
            capture_output=True,
            text=True,
            check=False,
        )


def test_a_running_guest_is_shut_down_changed_and_started(host):
    done = host.resize()
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["before"] == {"vcpus": 2, "memory_mib": 2048}
    state = host.get()
    expected = (
        XML.replace("2097152", "1048576")
        .replace(">2</vcpu>", ">1</vcpu>")
        .replace(
            "<topology sockets='1' dies='1' cores='2' threads='1'/>",
            "<topology sockets='1' cores='1' threads='1'/>",
        )
    )
    assert state["xml"] == expected  # everything else is byte for byte the same
    assert state["state"] == "running"
    changes = [c for c in host.commands() if c in ("shutdown", "define", "start")]
    assert changes == ["shutdown", "define", "start"]
    again = host.resize()
    assert again.returncode == 0 and not json.loads(again.stdout)["changed"]
    assert host.commands().count("shutdown") == 1


def test_values_may_arrive_as_strings(host):
    done = host.resize(vcpus="1", memory_mib="1024", start="False")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["after"] == {"vcpus": 1, "memory_mib": 1024}


def test_inspect_changes_nothing(host):
    done = host.resize("inspect")
    assert json.loads(done.stdout)["changed"] is True
    assert host.get()["xml"] == XML
    assert not {"shutdown", "define", "start"} & set(host.commands())


@pytest.mark.parametrize("start", [False, True])
def test_a_guest_found_off_is_started_only_when_asked(host, start):
    host.set(state="shut off")
    assert host.resize(start=start).returncode == 0
    assert host.get()["state"] == ("running" if start else "shut off")


def test_a_guest_that_does_not_shut_down_is_never_forced(host):
    host.set(obeys=False)
    done = host.resize()
    assert done.returncode == 1 and "did not shut down in 1 seconds" in done.stderr
    assert host.get()["xml"] == XML and "destroy" not in host.commands()


def test_the_old_size_comes_back_when_the_new_one_does_not_start(host):
    host.set(max_vcpus=1, xml=XML.replace(">2</vcpu>", ">1</vcpu>"))
    old = host.get()["xml"]
    host.set(max_vcpus=0)
    refused = host.resize(memory_mib=1536)
    assert refused.returncode == 1  # not even the old one starts here, but its definition is back
    assert host.get()["xml"] == old


def test_the_old_guest_runs_again_when_the_new_size_is_refused(host):
    host.set(max_vcpus=2)
    if (os.cpu_count() or 1) < 3:
        pytest.skip("needs three CPU threads")
    done = host.resize(vcpus=3)
    assert done.returncode == 1 and "The old size was put back" in done.stderr
    assert host.get()["xml"] == XML and host.get()["state"] == "running"


@pytest.mark.parametrize(
    ("values", "shown"),
    [
        ({"uuid": HOST_UUID}, "is not the guest"),
        ({"host_uuid": UUID}, "Wrong host"),
        ({"vcpus": 100000}, "CPU threads, fewer than 100000"),
        ({"memory_mib": 10**9}, "do not fit"),
    ],
)
def test_another_guest_or_a_size_the_host_lacks_is_refused(host, values, shown):
    done = host.resize(**values)
    assert done.returncode == 1 and shown in done.stderr
    assert host.get()["xml"] == XML and "shutdown" not in host.commands()


def test_a_definition_with_numa_or_pinning_is_refused(host):
    host.set(xml=XML.replace("<on_reboot>", "<vcpus/><on_reboot>"))
    done = host.resize()
    assert done.returncode == 1 and "resize it by hand" in done.stderr
    assert "shutdown" not in host.commands()


def test_one_lifecycle_change_at_a_time(host):
    directory = host.dir / "lock"
    directory.mkdir(mode=0o700)
    lock = directory / "host.lock"
    lock.touch(mode=0o600)
    with lock.open("rb") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        done = host.resize()
    assert done.returncode == 1 and "Another libvirt lifecycle change" in done.stderr
    assert host.get()["xml"] == XML


def drain(host, **values):
    want = {"idle": [], "units": ["a.service", "b.service"], "timeout": 1, **values}
    return subprocess.run(
        [sys.executable, "-I", str(DRAIN), json.dumps(want)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_services_stop_only_after_the_last_work_is_done(host):
    marks = host.dir / "work"
    marks.write_text("xx")
    work = 'p=$1; w=$(cat "$p"); printf "%s" "${w%x}" > "$p"; printf "%s" "$w"'
    done = drain(host, idle=["sh", "-c", work, "sh", str(marks)], timeout=30)
    assert done.returncode == 0, done.stderr
    assert host.get()["calls"] == [["systemctl", "disable", "--now", "a.service", "b.service"]]


@pytest.mark.parametrize("idle", [["echo", "busy"], ["false"]])
def test_nothing_stops_while_there_is_work_or_the_question_fails(host, idle):
    assert drain(host, idle=idle, timeout=0).returncode == 1
    assert host.get()["calls"] == []


def play(host, **settings):
    """The entry point through ansible-playbook: "guest" is this machine, and so is the libvirt host."""
    ansible = shutil.which("ansible-playbook")
    assert ansible, "ansible-playbook is a test dependency"
    collection = host.dir / "collections/ansible_collections/cookscodeinc"
    if not collection.exists():
        collection.mkdir(parents=True)
        (collection / "utils").symlink_to(ROOT)
    names = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}
    lock = str(host.dir / "lock/host.lock")
    variables = {
        "libvirt_guest_name": "agent-example",
        "libvirt_guest_expected_uuid": UUID,
        "libvirt_guest_expected_host_uuid": HOST_UUID,
        "libvirt_guest_vcpus": 1,
        "libvirt_guest_memory_mib": 1024,
        "libvirt_guest_resize_host": "kvm",
        "libvirt_guest_resize_reserve_mib": 0,
        "libvirt_guest_resize_units": ["a.service"],
        "libvirt_guest_resize_idle_command": ["true"],
        "libvirt_guest_shutdown_timeout": 15,
        **settings,
    }
    request = yaml.safe_load((ROLE / "vars/main.yml").read_text())["libvirt_guest_resize_request"]
    book = [
        {
            "hosts": "guest",
            "gather_facts": False,
            "tasks": [
                {
                    "ansible.builtin.include_role": {
                        "name": "cookscodeinc.utils.libvirt_guest",
                        "tasks_from": "resize",
                    },
                    # Only the lock's path differs: the real one is root's.
                    "vars": {"libvirt_guest_resize_request": {**request, "lock": lock}},
                }
            ],
        }
    ]
    (host.dir / "play.yml").write_text(yaml.safe_dump(book))
    (host.dir / "hosts.yml").write_text(yaml.safe_dump({"all": {"hosts": {"guest": names, "kvm": names}}}))
    (host.dir / "vars.json").write_text(json.dumps(variables))
    sudo = host.bin / "sudo"
    sudo.write_text('#!/bin/sh\nwhile [ "$1" != /bin/sh ] && [ $# -gt 1 ]; do shift; done\nexec "$@"\n')
    sudo.chmod(0o755)
    return subprocess.run(
        [
            ansible,
            "-i",
            str(host.dir / "hosts.yml"),
            str(host.dir / "play.yml"),
            "-e",
            f"@{host.dir / 'vars.json'}",
        ],
        cwd=host.dir,
        env={
            **os.environ,
            "ANSIBLE_COLLECTIONS_PATH": str(host.dir / "collections"),
            "ANSIBLE_LOCAL_TEMP": str(host.dir / "tmp"),
            "ANSIBLE_REMOTE_TEMP": str(host.dir / "tmp"),
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_BECOME_EXE": str(sudo),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_entry_point_drains_resizes_and_repeats_without_change(host):
    first = play(host, libvirt_guest_resize_restart_units=False)
    assert first.returncode == 0, first.stdout[-3000:] + first.stderr[-1000:]
    calls = host.commands()
    assert calls.index("systemctl") < calls.index("shutdown") < calls.index("start")
    assert "<vcpu placement='static'>1</vcpu>" in host.get()["xml"]
    host.set(calls=[])
    again = play(host, libvirt_guest_resize_restart_units=False)
    assert again.returncode == 0 and "changed=0" in again.stdout, again.stdout[-3000:]
    assert not {"systemctl", "shutdown", "define"} & set(host.commands())


def test_a_failed_resize_starts_the_services_again(host):
    host.set(saved="no", obeys=True, max_vcpus=0)
    failed = play(host)
    assert failed.returncode == 2 and "was not resized" in failed.stdout
    started = [c for c in host.get()["calls"] if c[0] == "systemctl" and "start" in c]
    assert started, host.get()["calls"]
