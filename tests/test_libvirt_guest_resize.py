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
GROW_ROOT = ROLE / "files/grow_root.py"
GIB = 1024**3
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
if command == "snapshot-list": end(state["snapshots"])
if command == "domblkinfo": end("Capacity:       %d\\nAllocation:     1\\nPhysical:       1" % state["capacity"])
if command == "blockresize":
    if state["state"] != "running": end("domain is not running", 1)
    assert args[2] == "vda" and args[3].endswith("B")
    state["capacity"] = int(args[3][:-1])
    if state["guest_sees"]: open(state["guest_sees"], "w").write(str(state["capacity"] // 512))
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
QEMU_IMG = """#!{python}
import json, os, sys
path = os.environ["FAKE_STATE"]
state = json.load(open(path))
state["calls"].append(["qemu-img", *sys.argv[1:]])
state["capacity"] = int(sys.argv[-1])
json.dump(state, open(path, "w"))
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
        for name, text in (("virsh", VIRSH), ("systemctl", SYSTEMCTL), ("qemu-img", QEMU_IMG)):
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
            snapshots="",
            capacity=0,
            guest_sees="",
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
            "cpu_memory": True,
            "vcpus": 1,
            "memory_mib": 1024,
            "reserve_mib": 0,
            "disk_gib": 0,
            "disk_reserve_gib": 0,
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
    # A run that holds the lock itself says so with an empty path.
    with lock.open("rb") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        assert host.resize(lock="").returncode == 0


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


def give_disk(host, gib=4, **changes):
    """The guest gets one disk, a sparse file of this machine, and a CD drive, which is no disk."""
    path = host.dir / "disk.qcow2"
    path.write_bytes(b"what the guest wrote")
    disk = f"""<devices>
    <disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='{path}'/><target dev='vda'/></disk>
    <disk type='file' device='cdrom'><target dev='sda'/></disk>
  </devices>
</domain>"""
    host.set(xml=XML.replace("</domain>", disk), capacity=gib * GIB, **changes)
    return path


def grow(host, action="grow", **values):
    return host.resize(action, **{"cpu_memory": False, "disk_gib": 6, **values})


def test_the_disk_of_a_running_guest_grows_while_it_runs(host):
    path = give_disk(host)
    xml = host.get()["xml"]
    done = grow(host)
    assert done.returncode == 0, done.stderr
    state = host.get()
    assert ["blockresize", UUID, "vda", f"{6 * GIB}B"] in state["calls"]
    assert (state["capacity"], state["state"], state["xml"]) == (6 * GIB, "running", xml)
    assert not {"shutdown", "define", "start", "qemu-img"} & set(host.commands())
    assert path.read_bytes() == b"what the guest wrote"
    host.set(calls=[])
    again = json.loads(grow(host).stdout)
    assert (again["changed"], again["restart"], again["disk"]["changed"]) == (False, False, False)
    assert "blockresize" not in host.commands()


def test_the_disk_of_a_guest_that_is_off_grows_in_its_file_and_it_stays_off(host):
    path = give_disk(host, state="shut off")
    done = grow(host)
    assert done.returncode == 0, done.stderr
    assert ["qemu-img", "resize", "-f", "qcow2", str(path), str(6 * GIB)] in host.get()["calls"]
    assert host.get()["capacity"] == 6 * GIB and host.get()["state"] == "shut off"
    assert not {"start", "blockresize"} & set(host.commands())


def test_the_vcpus_and_memory_stay_unless_they_are_asked_for(host):
    give_disk(host)
    asked = json.loads(grow(host, "inspect").stdout)
    assert (asked["restart"], asked["changed"]) == (False, True)
    assert asked["after"] == asked["before"] == {"vcpus": 2, "memory_mib": 2048}
    asked = json.loads(grow(host, "inspect", cpu_memory=True).stdout)
    assert (asked["restart"], asked["changed"]) == (True, True)


def test_everything_in_the_way_is_named_at_once_and_nothing_changes(host):
    give_disk(host, saved="yes")
    want = {"cpu_memory": True, "vcpus": 100000, "memory_mib": 10**9, "disk_gib": 10**6}
    looked = grow(host, "inspect", **want)
    assert looked.returncode == 0, looked.stderr
    obstacles = json.loads(looked.stdout)["obstacles"]
    assert len(obstacles) == 4
    for shown in ("a saved state", "fewer than 100000", "MiB plus", "GiB free"):
        assert sum(shown in obstacle for obstacle in obstacles) == 1, (shown, obstacles)
    for action in ("grow", "apply"):
        refused = grow(host, action, **want)
        assert refused.returncode == 1 and "a saved state" in refused.stderr and "GiB free" in refused.stderr
    assert not {"blockresize", "shutdown", "define"} & set(host.commands())


def test_a_disk_never_gets_smaller(host):
    give_disk(host, gib=8)
    done = grow(host)
    assert (
        done.returncode == 1 and "The disk has 8 GiB, more than the 6 GiB asked for. A disk only grows" in done.stderr
    )
    assert host.get()["capacity"] == 8 * GIB and "blockresize" not in host.commands()


def test_room_is_counted_for_a_full_disk_and_the_largest_size_that_fits_works(host):
    path = give_disk(host, gib=1)
    room = os.statvfs(path)
    free = room.f_bavail * room.f_frsize // GIB
    if free < 8:
        pytest.skip("needs 8 GiB free")
    reserve = free - 6
    refused = grow(host, disk_gib=free, disk_reserve_gib=reserve)
    assert refused.returncode == 1 and f"{reserve} GiB are kept for the host" in refused.stderr
    assert f"The file system of {path} has " in refused.stderr and " GiB free." in refused.stderr
    largest = int(refused.stderr.split("The largest size that fits is ")[1].split()[0])
    assert 2 < largest < free
    assert host.get()["capacity"] == GIB
    # One less than named: other programs write to this file system too.
    assert grow(host, disk_gib=largest - 1, disk_reserve_gib=reserve).returncode == 0
    none = grow(host, disk_gib=free, disk_reserve_gib=10**6)
    assert none.returncode == 1 and "No larger size fits" in none.stderr


@pytest.mark.parametrize(
    ("old", "new", "shown"),
    [
        ("type='qcow2'", "type='raw'", "not a qcow2 file"),
        ("device='cdrom'", "device='disk'", "has 2 disks, not one"),
    ],
)
def test_a_disk_the_role_does_not_know_is_refused(host, old, new, shown):
    give_disk(host)
    host.set(xml=host.get()["xml"].replace(old, new))
    done = grow(host)
    assert done.returncode == 1 and shown in done.stderr and "blockresize" not in host.commands()


def test_a_guest_with_snapshots_is_refused(host):
    give_disk(host, snapshots="before-update")
    assert "has snapshots" in grow(host).stderr
    assert "blockresize" not in host.commands()


class Inside:
    """The inside of a guest: a /sys and the four programs of its own, reached by a command of the host."""

    def __init__(self, host, disk_gib=4, file_system="ext4", start=227328):
        self.host, self.sys = host, host.dir / "guest/sys"
        self.vda = self.sys / "devices/vda"
        self.part = self.vda / "vda1"
        self.blocks = host.dir / "guest/blocks"
        self.bin = host.dir / "guest/bin"
        boot = self.vda / "vda14"
        for folder in (self.part, boot, self.bin, self.sys / "dev/block", self.sys / "class/dmi/id"):
            folder.mkdir(parents=True)
        (self.sys / "class/dmi/id/product_uuid").write_text(UUID.upper() + "\n")
        (self.sys / "dev/block/8:1").symlink_to(self.part)
        self.start = start
        for folder, number, begin in ((self.part, 1, self.start), (boot, 14, 2048)):
            (folder / "partition").write_text(f"{number}\n")
            (folder / "start").write_text(f"{begin}\n")
        self.sees(disk_gib)
        sectors = disk_gib * GIB // 512 - self.start - 33
        (self.part / "size").write_text(str(sectors))
        self.blocks.write_text(str(sectors // 8))
        log = f'echo "$(basename $0) $*" >> {host.dir}/guest/called\n'
        programs = {
            "findmnt": f"echo {file_system}",
            "dumpe2fs": f'echo "Block count:              $(cat {self.blocks})"; echo "Block size:               4096"',
            "growpart": f"""{log}n=$(( $(cat {self.vda}/size) - {self.start} - 33 ))
if [ $n -le $(( $(cat {self.part}/size) + 2048 )) ]; then echo NOCHANGE: no room; exit 1; fi
echo $n > {self.part}/size; echo CHANGED""",
            "resize2fs": f"{log}echo $(( $(cat {self.part}/size) / 8 )) > {self.blocks}",
        }
        for name, text in programs.items():
            (self.bin / name).write_text(f"#!/bin/sh\nPATH=/usr/bin:/bin\n{text}\n")
            (self.bin / name).chmod(0o755)
        # The way in: what comes on standard input runs in the guest, here with the guest's /sys and programs.
        way = host.dir / "into-guest"
        way.write_text(f"""#!{sys.executable}
import os, subprocess, sys
assert sys.argv[1:5] == ["/usr/bin/python3", "-I", "-B", "-"], sys.argv
code = sys.stdin.read()
for old, new in (('Path("/sys")', 'Path("{self.sys}")'), ('os.stat("/").st_dev', "os.makedev(8, 1)"),
                 (":/usr/sbin:/usr/bin:/sbin:/bin", ""), ("SEEN_IN = 30", "SEEN_IN = 1")):
    assert code.count(old) == 1, old
    code = code.replace(old, new)
env = dict(os.environ, PATH="{self.bin}")
sys.exit(subprocess.run([sys.executable, "-I", "-B", "-", *sys.argv[5:]], input=code, text=True, env=env).returncode)
""")
        way.chmod(0o755)
        self.command = [str(way)]

    def sees(self, gib):
        (self.vda / "size").write_text(str(gib * GIB // 512))

    def called(self):
        path = self.host.dir / "guest/called"
        return path.read_text().splitlines() if path.exists() else []

    def run(self, action="grow", gib=6, uuid=UUID):
        argv = [*self.command, "/usr/bin/python3", "-I", "-B", "-", action, uuid, str(gib * GIB)]
        return subprocess.run(argv, input=GROW_ROOT.read_text(), capture_output=True, text=True, check=False)


@pytest.mark.parametrize(
    ("start", "before", "after"),
    [(227328, 3.9, 5.9), (2099200, 3.0, 5.0)],
    ids=["ubuntu-22.04", "ubuntu-24.04-with-boot-before-it"],
)
def test_the_root_partition_and_file_system_grow_only_when_there_is_room(host, start, before, after):
    guest = Inside(host, start=start)
    assert guest.run("inspect").returncode == 0 and guest.called() == []
    guest.sees(6)
    done = guest.run()
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"changed": True, "before_gib": before, "after_gib": after}
    assert guest.called() == ["growpart /dev/vda 1", "resize2fs /dev/vda1"]
    again = guest.run()
    assert again.returncode == 0 and json.loads(again.stdout)["changed"] is False
    assert guest.called().count("resize2fs /dev/vda1") == 1


def test_a_run_cut_off_after_the_partition_is_finished(host):
    guest = Inside(host)
    guest.sees(6)
    (guest.part / "size").write_text(str(6 * GIB // 512 - guest.start - 33))
    done = guest.run()
    assert done.returncode == 0 and json.loads(done.stdout)["changed"] is True, done.stderr
    assert "resize2fs /dev/vda1" in guest.called()


def test_a_guest_that_does_not_see_the_new_size_is_not_touched(host):
    guest = Inside(host)
    done = guest.run()
    assert done.returncode == 1 and "The guest sees a root disk of" in done.stderr and guest.called() == []


def test_the_inside_names_all_its_obstacles_and_another_guest_is_refused(host):
    guest = Inside(host, file_system="xfs")
    (guest.bin / "growpart").unlink()
    (guest.vda / "vda14/start").write_text("99999999\n")
    done = guest.run("inspect", gib=2)
    assert done.returncode == 1 and guest.called() == []
    for shown in ("growpart is missing", "is xfs", "lies behind", "more than the"):
        assert shown in done.stderr
    assert "not " + HOST_UUID in guest.run("inspect", uuid=HOST_UUID).stderr


def play(host, check=False, **settings):
    """The entry point through ansible-playbook: "guest" is this machine, and so is the libvirt host."""
    ansible = shutil.which("ansible-playbook")
    assert ansible, "ansible-playbook is a test dependency"
    collection = host.dir / "collections/ansible_collections/cookscodeinc"
    if not collection.exists():
        collection.mkdir(parents=True)
        (collection / "utils").symlink_to(ROOT)
    names = {"ansible_connection": "local", "ansible_python_interpreter": sys.executable}
    lock = "" if "libvirt_network_lock_run" in settings else str(host.dir / "lock/host.lock")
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
            *(["--check"] if check else []),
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


def disk_play(host, guest, **settings):
    """The play runs on the libvirt host and reaches the guest by a command."""
    ours = {
        "libvirt_guest_resize_host": "",
        "libvirt_guest_resize_units": [],
        "libvirt_guest_resize_idle_command": [],
        "libvirt_guest_resize_cpu_memory": False,
        "libvirt_guest_resize_disk_gib": 6,
        "libvirt_guest_resize_disk_reserve_gib": 0,
        "libvirt_guest_resize_guest_command": guest.command,
    }
    return play(host, **{**ours, **settings})


def test_the_entry_point_grows_disk_and_file_system_without_a_restart_and_repeats_without_change(host):
    give_disk(host)
    guest = Inside(host)
    host.set(guest_sees=str(guest.vda / "size"))
    looked = disk_play(host, guest, check=True)
    assert looked.returncode == 0 and host.get()["capacity"] == 4 * GIB, looked.stdout[-3000:]
    first = disk_play(host, guest)
    assert first.returncode == 0 and "changed=2" in first.stdout, first.stdout[-3000:] + first.stderr[-1000:]
    assert host.get()["capacity"] == 6 * GIB
    assert guest.called() == ["growpart /dev/vda 1", "resize2fs /dev/vda1"]
    assert not {"shutdown", "define", "start"} & set(host.commands())
    again = disk_play(host, guest)
    assert again.returncode == 0 and "changed=0" in again.stdout, again.stdout[-3000:]


def test_the_entry_point_grows_the_disk_of_a_guest_that_is_off_and_finishes_when_it_runs(host):
    give_disk(host, state="shut off")
    guest = Inside(host)
    first = disk_play(host, guest)
    assert first.returncode == 0 and "changed=1" in first.stdout, first.stdout[-3000:]
    assert host.get()["state"] == "shut off" and guest.called() == []
    host.set(state="running")
    guest.sees(6)
    second = disk_play(host, guest)
    assert second.returncode == 0 and "changed=1" in second.stdout, second.stdout[-3000:]
    assert "resize2fs /dev/vda1" in guest.called()


def test_the_entry_point_shows_the_obstacles_of_host_and_guest_together(host):
    give_disk(host)
    guest = Inside(host, file_system="xfs")
    done = disk_play(host, guest, libvirt_guest_resize_disk_gib=10**6)
    assert done.returncode == 2 and "nothing was changed" in done.stdout
    assert "GiB free" in done.stdout and "Inside the guest" in done.stdout and "is xfs" in done.stdout
    assert not {"blockresize", "shutdown"} & set(host.commands()) and guest.called() == []


def test_a_run_with_its_own_lock_resizes_from_the_host_alone(host):
    give_disk(host)
    guest = Inside(host)
    alone = {
        "libvirt_guest_resize_cpu_memory": True,
        "libvirt_guest_resize_guest_command": [],
        "libvirt_guest_resize_in_guest": False,
        "libvirt_network_lock_run": "run-1",
    }
    refused = disk_play(host, guest, **alone, libvirt_guest_lock_argv=["sh", "-c", "echo not held >&2; exit 1"])
    assert refused.returncode == 2 and "not held" in refused.stdout, refused.stdout[-3000:]
    assert not {"blockresize", "shutdown"} & set(host.commands())
    done = disk_play(host, guest, **alone, libvirt_guest_lock_argv=["true"])
    assert done.returncode == 0, done.stdout[-3000:]
    assert host.get()["capacity"] == 6 * GIB and "<vcpu placement='static'>1</vcpu>" in host.get()["xml"]
    assert guest.called() == []


def test_a_larger_disk_needs_a_way_into_the_guest(host):
    give_disk(host)
    done = disk_play(host, Inside(host), libvirt_guest_resize_guest_command=[])
    assert done.returncode == 2 and "libvirt_guest_resize_guest_command" in done.stdout
    assert host.commands() == []
