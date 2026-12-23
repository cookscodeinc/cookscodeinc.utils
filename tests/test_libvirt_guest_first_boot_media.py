# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_guest, entry point first_boot_media: the program and the tasks, run for real against a fake virsh.

virt-install starts a new guest with the cloud-init ISO in a CD drive and saves the definition with that drive
empty. The running guest keeps the medium, and the role's start check refuses it. The entry point takes exactly that
medium off the running guest. The last test runs the role's real start check on the definitions before and after.
"""

import importlib.util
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
PROGRAM = ROLE / "files/first_boot_media.py"
UUID = "11111111-2222-4333-8444-555555555555"
OTHER = "99999999-2222-4333-8444-555555555555"
ISO = "/var/lib/libvirt/boot/virtinst-example-cloudinit.iso"
DISK = "/var/lib/libvirt/images/agent-example/disk.qcow2"


def definition(*media: tuple[str, str | None]) -> str:
    """A guest with one disk and the given CD drives (drive name, medium or None)."""
    drives = "".join(
        f"<disk type='file' device='cdrom'><driver name='qemu' type='raw'/>"
        f"{f'<source file={medium!r}/>' if medium else ''}<target dev='{name}' bus='sata'/><readonly/></disk>"
        for name, medium in media
    )
    return (
        f"<domain type='kvm'><name>agent-example</name><uuid>{UUID}</uuid><devices>"
        f"<disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='{DISK}'/>"
        f"<target dev='vda' bus='virtio'/></disk>{drives}</devices></domain>"
    )


# What virt-install leaves: the running guest holds the ISO, the saved definition has the drive empty.
FIRST_BOOT = {"live": definition(("sda", ISO)), "saved": definition(("sda", None))}
VIRSH = """#!{python}
import json, os, re, sys
path = os.environ["FAKE_STATE"]
state = json.load(open(path))
args = sys.argv[3:]
state["calls"].append(args)
def end(text="", code=0):
    json.dump(state, open(path, "w"))
    (sys.stdout if code == 0 else sys.stderr).write(text + "\\n")
    sys.exit(code)
command = args[0]
if state.get("hangs"):
    import time
    time.sleep(30)
if command == "domuuid":
    # As the real virsh: this command finds a guest by its name, never by its UUID.
    if args[1] != "agent-example": end("error: failed to get domain '%s'" % args[1], 1)
    end(state["uuid"])
# Stricter than the real virsh, on purpose: once the name is checked, the program must go by the UUID.
asked = [a for a in args[1:] if not a.startswith("--")][0]
if asked != state["uuid"]: end("error: failed to get domain '%s'" % asked, 1)
if command == "domstate": end(state["state"])
if command == "dumpxml": end(state["saved" if "--inactive" in args else "live"])
if command == "change-media":
    assert args[3:] == ["--eject", "--live"], args
    if state["locked"]: end("error: Unable to eject media", 1)
    if state["obeys"]:
        # As libvirt 8 does: the emptied drive keeps an empty source with its place in the storage chain.
        state["live"] = re.sub(r"<source file='[^']*'/>(<target dev='%s')" % args[2], r"<source index='3'/>\\1", state["live"])
    end("Successfully ejected media.")
end("unknown " + command, 1)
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
        program = self.bin / "virsh"
        program.write_text(VIRSH.replace("{python}", sys.executable))
        program.chmod(0o755)
        monkeypatch.setenv("PATH", f"{self.bin}:{os.environ['PATH']}")
        monkeypatch.setenv("FAKE_STATE", str(self.path))
        self.set(**FIRST_BOOT, uuid=UUID, state="running", locked=False, obeys=True, calls=[])

    def get(self):
        return json.loads(self.path.read_text())

    def set(self, **values):
        state = self.get() if self.path.exists() else {}
        self.path.write_text(json.dumps({**state, **values}))

    def ejects(self):
        return [call[2] for call in self.get()["calls"] if call[0] == "change-media"]

    def run(self, action, name="agent-example", uuid=UUID, *, program=None, env=None):
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", program or PROGRAM.read_text(), "qemu:///system", name, uuid, action],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )


def answer(done):
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_first_boots_medium_is_found_and_taken_off_once(host):
    assert answer(host.run("inspect")) == {"state": "running", "media": ["sda"], "changed": False}
    assert host.ejects() == []
    assert answer(host.run("eject")) == {"state": "running", "media": ["sda"], "changed": True}
    assert host.ejects() == ["sda"] and ISO not in host.get()["live"] and "<source index='3'/>" in host.get()["live"]
    # A second run finds nothing and touches nothing.
    host.set(calls=[])
    assert answer(host.run("eject")) == {"state": "running", "media": [], "changed": False}
    assert host.ejects() == []


def test_a_medium_the_saved_definition_also_has_is_the_guests_own(host):
    host.set(
        live=definition(("sda", ISO), ("sdb", "/srv/own.iso")), saved=definition(("sda", None), ("sdb", "/srv/own.iso"))
    )
    assert answer(host.run("eject"))["media"] == ["sda"]
    assert host.ejects() == ["sda"] and "/srv/own.iso" in host.get()["live"]


@pytest.mark.parametrize("state", ["shut off", "paused"])
def test_a_guest_that_does_not_run_is_left_alone(host, state):
    host.set(state=state)
    assert answer(host.run("eject")) == {"state": state, "media": [], "changed": False}
    assert host.ejects() == []


def test_another_guest_of_that_name_or_a_name_that_does_not_exist_is_refused(host):
    host.set(uuid=OTHER)
    refused = host.run("eject")
    assert refused.returncode != 0 and f"agent-example is not the guest {UUID}" in refused.stderr
    host.set(uuid=UUID)
    unknown = host.run("eject", name="agent-other")
    assert unknown.returncode != 0 and "failed to get domain" in unknown.stderr
    malformed = host.run("eject", uuid="agent-example")
    assert malformed.returncode != 0 and "its name and its UUID" in malformed.stderr
    assert host.ejects() == []


def test_a_drive_that_does_not_open_stops_the_run_with_the_reason(host):
    host.set(locked=True)
    refused = host.run("eject")
    assert refused.returncode != 0 and "Unable to eject media" in refused.stderr
    # virsh says done but the medium is still there: never reported as done.
    host.set(locked=False, obeys=False)
    still = host.run("eject")
    assert still.returncode != 0 and "still in the running guest after the eject: sda" in still.stderr


def test_two_media_left_from_the_first_boot_are_both_taken_off(host):
    host.set(live=definition(("sda", ISO), ("sdb", ISO)), saved=definition(("sda", None), ("sdb", None)))
    assert answer(host.run("eject")) == {"state": "running", "media": ["sda", "sdb"], "changed": True}
    assert host.ejects() == ["sda", "sdb"] and ISO not in host.get()["live"]


def test_a_cd_drive_with_a_name_it_does_not_expect_stops_the_run_before_any_change(host):
    host.set(live=definition(("sda", ISO), ("fda", ISO)), saved=definition(("sda", None), ("fda", None)))
    for action in ("inspect", "eject"):
        refused = host.run(action)
        assert refused.returncode != 0 and "unexpected CD drive name 'fda'" in refused.stderr
    assert host.ejects() == []


def test_every_error_ends_in_one_line_and_virsh_has_a_time_limit(host):
    """The task shows the program's one line, never a traceback; a virsh that hangs is cut off."""
    host.set(live="<domain><devices>")
    broken = host.run("inspect")
    assert broken.returncode != 0 and broken.stderr.startswith("First boot medium refused: ParseError"), broken.stderr
    missing = host.run("inspect", env={**os.environ, "PATH": str(host.dir / "nowhere")})
    assert missing.returncode != 0, missing.stdout
    assert missing.stderr.startswith("First boot medium refused: FileNotFoundError"), missing.stderr
    host.set(hangs=True)
    quick = PROGRAM.read_text().replace("TIMEOUT = 60", "TIMEOUT = 1")
    assert "TIMEOUT = 1\n" in quick
    slow = host.run("inspect", program=quick)
    assert slow.returncode != 0 and slow.stderr.startswith("First boot medium refused: TimeoutExpired"), slow.stderr
    assert "Traceback" not in broken.stderr + missing.stderr + slow.stderr


def test_both_commands_run_as_root_and_only_the_look_runs_in_check_mode():
    tasks = yaml.safe_load((ROLE / "tasks/first_boot_media.yml").read_text(encoding="utf-8"))
    look, take = [task for task in tasks if "ansible.builtin.command" in task]
    assert look["become"] is True and take["become"] is True
    assert look["check_mode"] is False and "check_mode" not in take
    assert "not ansible_check_mode" in take["when"]


def play(host, *arguments):
    """The entry point through ansible-playbook, on this machine."""
    ansible = shutil.which("ansible-playbook")
    assert ansible, "ansible-playbook is a test dependency"
    collection = host.dir / "collections/ansible_collections/cookscodeinc"
    if not collection.exists():
        collection.mkdir(parents=True)
        (collection / "utils").symlink_to(ROOT)
    names = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}
    book = [
        {
            "hosts": "kvm",
            "gather_facts": False,
            "tasks": [
                {
                    "ansible.builtin.include_role": {
                        "name": "cookscodeinc.utils.libvirt_guest",
                        "tasks_from": "first_boot_media",
                    },
                    "vars": {"libvirt_guest_name": "agent-example", "libvirt_guest_expected_uuid": UUID},
                }
            ],
        }
    ]
    (host.dir / "play.yml").write_text(yaml.safe_dump(book))
    (host.dir / "hosts.yml").write_text(yaml.safe_dump({"all": {"hosts": {"kvm": names}}}))
    sudo = host.bin / "sudo"
    sudo.write_text('#!/bin/sh\nwhile [ "$1" != /bin/sh ] && [ $# -gt 1 ]; do shift; done\nexec "$@"\n')
    sudo.chmod(0o755)
    return subprocess.run(
        [ansible, "-i", str(host.dir / "hosts.yml"), str(host.dir / "play.yml"), *arguments],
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


def test_the_entry_point_takes_the_medium_off_and_repeats_without_change(host):
    first = play(host)
    assert first.returncode == 0 and "changed=1" in first.stdout, first.stdout[-3000:] + first.stderr[-1000:]
    assert host.ejects() == ["sda"]
    host.set(calls=[])
    again = play(host)
    assert again.returncode == 0 and "changed=0" in again.stdout, again.stdout[-3000:]
    assert host.ejects() == []


def test_a_failed_eject_shows_the_programs_reason(host):
    host.set(locked=True)
    failed = play(host)
    shown = failed.stdout + failed.stderr
    assert failed.returncode == 2 and "non-zero return code" in shown, shown[-3000:]
    assert "First boot medium refused: virsh change-media failed: error: Unable to eject media" in shown, shown[-3000:]
    assert host.ejects() == ["sda"] and ISO in host.get()["live"]


def test_check_mode_looks_and_changes_nothing(host):
    looked = play(host, "--check")
    assert looked.returncode == 0 and "changed=0" in looked.stdout, looked.stdout[-3000:] + looked.stderr[-1000:]
    assert host.ejects() == [] and ISO in host.get()["live"]


def test_the_roles_own_start_check_refuses_the_medium_and_accepts_the_guest_after_it(host):
    """The reason for the entry point: connected_lifecycle_probe.py, the check behind state started."""
    spec = importlib.util.spec_from_file_location("probe", ROLE / "files/connected_lifecycle_probe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)

    def connected(text):
        # The probe wants a guest on its own network; the definitions here only add what it asks for.
        return text.replace(
            "<devices>",
            "<on_reboot>destroy</on_reboot><devices><interface type='network'>"
            "<source network='agent-example'/></interface>",
        )

    scope = ("agent-example", UUID, "agent-example", Path(DISK))
    with pytest.raises(ValueError, match="Unexpected guest media"):
        probe.verify_domain(connected(host.get()["live"]), scope, live=True)
    probe.verify_domain(connected(host.get()["saved"]), scope)
    assert answer(host.run("eject"))["changed"] is True
    # The emptied drive keeps <source index='3'/> in the running guest: accepted there, and only there.
    emptied = connected(host.get()["live"])
    assert "<source index='3'/>" in emptied
    probe.verify_domain(emptied, scope, live=True)
    with pytest.raises(ValueError, match="Unexpected guest media"):
        probe.verify_domain(emptied, scope)
    # An empty backing-store element says "nothing behind it", as libvirt writes for every disk.
    probe.verify_domain(emptied.replace("<source index='3'/>", "<source index='3'/><backingStore/>"), scope, live=True)
    for medium in (
        "<source index='3' file='/srv/other.iso'/>",
        "<source index='3'><host name='x'/></source>",
        "<source index='0'/>",
        "<source dev='/dev/sr0'/>",
        "<source index='3'/><source file='/srv/other.iso'/>",
        "<source index='3'/><backingStore type='file'><source file='/srv/other.iso'/></backingStore>",
        "<source index='3'/><mirror type='file'><source file='/srv/other.iso'/></mirror>",
    ):
        with pytest.raises(ValueError, match="Unexpected guest media"):
            probe.verify_domain(emptied.replace("<source index='3'/>", medium), scope, live=True)
