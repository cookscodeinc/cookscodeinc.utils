# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A stand-in libvirt host for the teardown tests: virsh and nft that keep guests, networks, storage pools and firewall
tables in one JSON file, and a run of the real libvirt_guest and libvirt_network roles against it.

Three things differ from a real host, and nothing else: the guest and guard folders lie in the test's folder, the
lifecycle lock lies there too, and the account that runs the test is "root".
"""

import contextlib
import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

from disk_standins import AS_ROOT, PATH, PLAYBOOK, ROOT, executable

HOST_UUID = "99999999-2222-4333-8444-555555555555"
NAME, UUID = "agent-example", "11111111-2222-4333-8444-555555555555"
NETWORK_UUID, BRIDGE = "22222222-2222-4333-8444-555555555555", "virbr-example"
TABLE, SUBNET = "cookscodeinc_agent_guard_virbr_example", "192.0.2.32/28"
OTHER, OTHER_UUID = "agent-other", "33333333-2222-4333-8444-555555555555"
OTHER_NETWORK_UUID, OTHER_BRIDGE = "44444444-2222-4333-8444-555555555555", "virbr-other"
OTHER_TABLE = "cookscodeinc_agent_guard_virbr_other"

HOST = '''#!{python}
"""virsh and nft of the stand-in host (the name this file is called by decides which)."""
import json, os, sys

path = os.environ["FAKE_HOST"]
host = json.load(open(path))
program, args = os.path.basename(sys.argv[0]), sys.argv[1:]


def end(text="", code=0):
    json.dump(host, open(path, "w"))
    print(text, file=sys.stderr if code else sys.stdout)
    sys.exit(code)


def change(what):
    """Record a command that changes the host; the one named in "fail" fails once instead."""
    host["changes"].append(what)
    if host["fail"] == what.split()[0]:
        host["fail"] = ""
        end("error: " + what + " failed", 1)


def find(kind, key):
    for name, item in host[kind].items():
        if key in (name, item.get("uuid")):
            return name, item
    end("error: failed to get " + kind[:-1] + " '" + key + "'", 1)


def listed(kind, active):
    names = [n for n, i in host[kind].items() if "--all" in args or i[active]]
    return [n for n in names if "--persistent" not in args or host[kind][n]["persistent"]]


if program == "nft":
    if args[:2] == ["--check", "--file"]:
        end()
    tables = host["tables"]
    if args == ["-j", "list", "tables"]:
        end(json.dumps({"nftables": [{"metainfo": {}}] + [
            {"table": {"family": t["family"], "name": n, "handle": 1}} for n, t in tables.items()]}))
    as_json, args = args[0] == "-j", [a for a in args if a != "-j"]
    verb, name = args[0], args[-1]
    if args[1:3] != ["table", "inet"] or name not in tables:
        end("Error: No such file or directory", 1)
    if verb == "delete":
        change("nft-delete " + name)
        del tables[name]
        end()
    if not as_json:
        end(tables[name]["text"])
    rules = [{"rule": {"family": "inet", "table": name, "chain": "input", "handle": 5, **(
        {"comment": line.split('comment "')[1].rstrip('"')} if 'comment "' in line else {})}}
        for line in tables[name]["text"].splitlines() if "iifname" in line or "oifname" in line]
    end(json.dumps({"nftables": [{"table": {"family": "inet", "name": name}}] + rules}))

read_only = args[0] == "-r"
args = args[3:] if read_only else args[2:]
command, key = args[0], next((a for a in args[1:] if not a.startswith("--")), "")
if read_only and command in ("shutdown", "undefine", "net-destroy", "net-undefine", "pool-destroy", "pool-undefine"):
    end("error: operation forbidden: read only access prevents " + command, 1)
if command == "capabilities":
    end("<capabilities><host><uuid>" + host["uuid"] + "</uuid></host></capabilities>")
if command == "list":
    for guest in host["guests"].values():
        guest["on"] = guest["state"] == "running"
    names = listed("guests", "on")
    end("\\n".join(host["guests"][n]["uuid"] for n in names) if "--uuid" in args else "\\n".join(names) + "\\n")
if command == "net-list":
    end("\\n".join(listed("networks", "active")) + "\\n")
if command == "pool-list":
    end("\\n".join("%-20s" % n for n in listed("pools", "active")) + "\\n")

if command.startswith("net-"):
    name, network = find("networks", key)
    if command == "net-uuid":
        if key != name:
            end("error: failed to get network '" + key + "'", 1)
        end(network["uuid"] + "\\n")
    if command == "net-dumpxml":
        end(network["xml"])
    change(command + " " + name)
    if command == "net-destroy":
        if not network["active"]:
            end("error: Requested operation is not valid: network '" + name + "' is not active", 1)
        network["active"] = False
    elif command == "net-undefine":
        network["persistent"] = False
    if not network["active"] and not network["persistent"]:
        del host["networks"][name]
    end()
if command.startswith("pool-"):
    name, pool = find("pools", key)
    if command == "pool-dumpxml":
        end(pool["xml"])
    change(command + " " + name)
    if command == "pool-destroy":
        pool["active"] = False
    elif command == "pool-undefine":
        if pool["active"]:
            end("error: Requested operation is not valid: storage pool '" + name + "' is still active", 1)
        pool["persistent"] = False
    if not pool["active"] and not pool["persistent"]:
        del host["pools"][name]
    end()

name, guest = find("guests", key)
if command == "domuuid":
    # Real virsh (measured, libvirt 8.0.0): domuuid finds a guest by its name only; the other commands take the UUID.
    if key != name:
        end("error: failed to get domain '" + key + "'", 1)
    end(guest["uuid"] + "\\n")
if command == "domstate":
    reason = " (" + ("booted" if guest["state"] == "running" else "shutdown") + ")"
    end(guest["state"] + (reason if "--reason" in args else "") + "\\n")
if command == "dominfo":
    end("Persistent:     yes\\nAutostart:      disable\\nManaged save:   " + guest["saved"])
if command == "dumpxml":
    end(guest["xml"] if "--inactive" in args or guest["state"] != "running" else guest["live"])
if command in ("snapshot-list", "checkpoint-list"):
    end("\\n".join(guest[command.split("-")[0] + "s"]))
change(command + " " + name)
if command == "shutdown":
    if guest["obeys"]:
        guest["state"] = "shut off"
    end()
if command == "undefine":
    if guest["saved"] == "yes" or guest["snapshots"] or guest["checkpoints"]:
        end("error: Failed to undefine domain '" + name + "'", 1)
    del host["guests"][name]
    end()
end("error: unknown command: '" + command + "'", 1)
'''
SUDO = '#!/bin/sh\nwhile [ "$1" != /bin/sh ] && [ $# -gt 1 ]; do shift; done\nexec "$@"\n'


def guest(name: str, uuid: str, folder: Path, *, nested: bool = False, state: str = "running") -> dict:
    """A guest as libvirt_guest makes it: the saved definition, and the running one with libvirt's run-time attributes.
    Its CD drive still holds the first boot's cloud-init medium (ordinary guest here) or was emptied since, which leaves
    a source without a file (nested guest here; measured, libvirt 8.0.0)."""
    policy = "restart" if nested else "destroy"
    feature = "<feature policy='require' name='svm'/>" if nested else "<feature policy='disable' name='svm'/>"
    xml = f"""<domain type='kvm'>
  <name>{name}</name>
  <uuid>{uuid}</uuid>
  <memory unit='KiB'>2097152</memory>
  <vcpu placement='static'>2</vcpu>
  <os><type arch='x86_64' machine='pc-q35-6.2'>hvm</type><boot dev='hd'/></os>
  <cpu mode='host-passthrough' check='none' migratable='on'>{feature}</cpu>
  <on_poweroff>destroy</on_poweroff>
  <on_reboot>{policy}</on_reboot>
  <devices>
    <disk type='file' device='disk'>
      <driver name='qemu' type='qcow2'/>
      <source file='{folder}/disk.qcow2'/>
      <target dev='vda' bus='virtio'/>
    </disk>
    <disk type='file' device='cdrom'><target dev='sda' bus='sata'/><readonly/></disk>
    <interface type='network'><source network='{name}'/><model type='virtio'/></interface>
  </devices>
</domain>"""
    medium = "index='3'" if nested else "file='/var/lib/libvirt/boot/virtinst-x-cloudinit.iso' index='1'"
    live = xml.replace("device='cdrom'>", f"device='cdrom'><source {medium}/>").replace(
        f"<source network='{name}'/>", f"<source network='{name}' portid='x' bridge='virbr-x'/>"
    )
    return {
        "uuid": uuid,
        "xml": xml,
        "live": live,
        "state": state,
        "obeys": True,
        "saved": "no",
        "snapshots": [],
        "checkpoints": [],
    }


def network(name: str, uuid: str, bridge: str, address: str) -> dict:
    xml = (
        f"<network>\n  <name>{name}</name>\n  <uuid>{uuid}</uuid>\n  <bridge name='{bridge}' stp='off' delay='0'/>\n"
        f"  <dns enable='no'/>\n  <ip address='{address}' prefix='28'/>\n</network>"
    )
    return {"uuid": uuid, "xml": xml, "active": True, "persistent": True}


def pool(folder: Path) -> dict:
    """The storage pool virt-install makes for the folder of a new guest's disk."""
    xml = f"<pool type='dir'><name>{folder.name}</name><target><path>{folder}</path></target></pool>"
    return {"xml": xml, "active": True, "persistent": True}


def guard_text(table: str, bridge: str, host: str, address: str) -> str:
    """The guard as `nft list table` prints it: the role's own template, which it compares the live guard with."""
    template = (ROOT / "roles/libvirt_network/templates/guard-list.nft.j2").read_text()
    return (
        Environment(undefined=StrictUndefined, autoescape=False)
        .from_string(template)
        .render(
            libvirt_network_guard_table=table,
            libvirt_network_bridge=bridge,
            libvirt_network_addresses={"host": host, "guest": address},
        )
    )


class Host:
    """One host with two VMs: agent-example, which a test removes, and agent-other, which must never change."""

    def __init__(self, directory: Path, *, nested: bool = False):
        self.dir = directory
        self.state = directory / "host.json"
        self.images, self.guards = directory / "images", directory / "guards"
        self.folder = self.images / NAME
        self.lock = directory / "lock/host.lock"
        self.programs = directory / "bin"
        for path, mode in (
            (self.programs, 0o755),
            (self.images, 0o755),
            (self.guards, 0o700),
            (self.lock.parent, 0o700),
        ):
            path.mkdir(mode=mode)
            path.chmod(mode)
        self.lock.touch(mode=0o600)
        for name in (NAME, OTHER):
            (self.images / name).mkdir()
            (self.images / name).chmod(0o755)
            for file in ("disk.qcow2", "user-data.yml", "network-config.yml"):
                (self.images / name / file).write_text(f"{file} of {name}")
        for name in ("virsh", "nft"):
            executable(self.programs / name, HOST.replace("{python}", sys.executable))
        executable(self.programs / "sudo", SUDO)
        self.set(
            uuid=HOST_UUID,
            guests={
                NAME: guest(NAME, UUID, self.folder, nested=nested),
                OTHER: guest(OTHER, OTHER_UUID, self.images / OTHER),
            },
            networks={
                NAME: network(NAME, NETWORK_UUID, BRIDGE, "192.0.2.33"),
                OTHER: network(OTHER, OTHER_NETWORK_UUID, OTHER_BRIDGE, "192.0.2.49"),
            },
            pools={NAME: pool(self.folder), OTHER: pool(self.images / OTHER)},
            tables={
                TABLE: {"family": "inet", "text": guard_text(TABLE, BRIDGE, "192.0.2.33", "192.0.2.34")},
                OTHER_TABLE: {
                    "family": "inet",
                    "text": guard_text(OTHER_TABLE, OTHER_BRIDGE, "192.0.2.49", "192.0.2.50"),
                },
            },
            changes=[],
            fail="",
        )
        self._install_roles()

    def _install_roles(self) -> None:
        """A copy of both roles; in it the lifecycle lock is this test's file and its "root" is this account."""
        self.collections = self.dir / "collections"
        roles = self.collections / "ansible_collections/cookscodeinc/utils/roles"
        for role in ("libvirt_guest", "libvirt_network"):
            shutil.copytree(ROOT / "roles" / role, roles / role)
        lock = roles / "libvirt_network/files/lifecycle_lock.py"
        text = lock.read_text()
        for old, new in (
            ('Path("/run/cookscodeinc-libvirt-lifecycle/host.lock")', f'Path("{self.lock}")'),
            ("os.geteuid() == 0", "True"),
            (
                'verify_lock(LOCK, Path("/proc"), 0, os.getppid())',
                'verify_lock(LOCK, Path("/proc"), os.getuid(), os.getppid())',
            ),
        ):
            assert text.count(old) == 1, old
            text = text.replace(old, new)
        lock.write_text(text)
        self.roles = roles

    def get(self) -> dict:
        return json.loads(self.state.read_text())

    def set(self, **values) -> None:
        state = self.get() if self.state.exists() else {}
        self.state.write_text(json.dumps({**state, **values}))

    def edit(self, kind: str, name: str, **values) -> None:
        items = self.get()[kind]
        items[name].update(values)
        self.set(**{kind: items})

    def snapshot(self) -> tuple[dict, dict]:
        """Everything a refused run must leave alone: the host's state (without the commands) and every file."""
        state = {key: value for key, value in self.get().items() if key not in ("changes", "fail")}
        for item in state["guests"].values():
            item.pop("on", None)
        files = {
            str(path.relative_to(self.dir)): path.read_bytes() if path.is_file() else b""
            for top in (self.images, self.guards)
            for path in sorted(top.rglob("*"))
        }
        return state, files

    @contextlib.contextmanager
    def locked(self, hold: bool):
        with self.lock.open("rb") as holder:
            if hold:
                fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def ansible(self, plays: list, *options: str, hold: bool = True) -> subprocess.CompletedProcess:
        (self.dir / "play.yml").write_text(yaml.safe_dump(plays))
        # What only a real host has at its fixed place.
        places = {
            "ansible_python_interpreter": str(AS_ROOT),
            "libvirt_guest_directory": str(self.folder),
            "libvirt_network_guard_dir": str(self.guards),
        }
        with self.locked(hold):
            return subprocess.run(
                [
                    str(PLAYBOOK),
                    "-i",
                    "localhost,",
                    "-c",
                    "local",
                    "-e",
                    json.dumps(places),
                    *options,
                    str(self.dir / "play.yml"),
                ],
                cwd=self.dir,
                env={
                    **os.environ,
                    "PATH": f"{self.programs}:{PATH}",
                    "FAKE_HOST": str(self.state),
                    "ANSIBLE_COLLECTIONS_PATH": str(self.collections),
                    "ANSIBLE_LOCAL_TEMP": str(self.dir / "tmp"),
                    "ANSIBLE_REMOTE_TEMP": str(self.dir / "tmp"),
                    "ANSIBLE_BECOME_EXE": str(self.programs / "sudo"),
                    "ANSIBLE_NOCOLOR": "1",
                    "ANSIBLE_PIPELINING": "True",
                },
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
            )
