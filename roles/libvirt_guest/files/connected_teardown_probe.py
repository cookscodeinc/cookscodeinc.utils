# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Look at a guest that has a network before it is removed. Changes nothing; refuses anything unexpected.

Usage: connected_teardown_probe.py JSON

JSON: uri, name, uuid, host_uuid, network, network_uuid, directory (the guest's own folder), name_prefix (what the guest's
name begins with) and network_from_caller (the network is the caller's and may have any name).

Prints JSON: state ("running", "shut off" or "absent"), definition_sha256, directory (the folder exists), files (full
paths: the disk the definition names and the role's first-boot files, those that exist) and pools (the libvirt storage
pools of the folder; virt-install makes one, with autostart, for every new guest).
"""

import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

FIRST_BOOT = {"user-data.yml", "network-config.yml", "guest-uuid"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


class Guest:
    def __init__(self, want):
        self.want = want
        self.name, self.uuid = want["name"], want["uuid"]
        self.directory = Path(want["directory"])

    def virsh(self, *args):
        return subprocess.check_output(
            ["virsh", "-r", "-c", self.want["uri"], *args],
            text=True,
            timeout=30,
            env={**os.environ, "LC_ALL": "C"},
        ).strip()

    def names(self, *args):
        return [line.strip() for line in self.virsh(*args).splitlines() if line.strip()]

    def check_request(self):
        for key in ("uuid", "host_uuid", "network_uuid"):
            require(str(uuid.UUID(self.want[key])) == self.want[key], f"{key} is not a UUID in its usual form")
        prefix = re.escape(self.want.get("name_prefix", "vm-"))
        network = r"[a-z0-9][a-z0-9-]{0,48}" if self.want.get("network_from_caller") else re.escape(self.want.get("network_prefix", "vm-")) + r"[a-z0-9][a-z0-9-]{0,35}"
        for value, form in ((self.name, prefix + r"[a-z0-9][a-z0-9-]{0,35}"), (self.want["network"], network)):
            require(re.fullmatch(form, value), f"{value!r} is not a name this role may remove")
        require(self.directory.is_absolute() and self.directory.name == self.name, "The folder is not this guest's own")
        host = ET.fromstring(self.virsh("capabilities")).findtext("host/uuid")
        require(host == self.want["host_uuid"], f"this is the host {host}, not {self.want['host_uuid']}")

    def is_defined(self):
        """True when the exact guest exists; its name on another guest, or its UUID under another name, is refused."""
        if self.name in self.names("list", "--all", "--name"):
            found = self.virsh("domuuid", self.name)
            require(found == self.uuid, f"{self.name} is another guest ({found}), not {self.uuid}")
            return True
        require(self.uuid not in self.names("list", "--all", "--uuid"), f"the guest {self.uuid} is not {self.name}")
        return False

    def check_network(self):
        """A network that is already gone has no UUID left to compare; the guest's own UUID still decides."""
        network = self.want["network"]
        if network in self.names("net-list", "--all", "--name"):
            found = self.virsh("net-uuid", network)
            require(found == self.want["network_uuid"], f"{network} is another network ({found})")

    def check_definition(self, xml):
        """The disk of the definition: one file, directly in the guest's own folder."""
        require("<!DOCTYPE" not in xml, "Unsafe domain XML")
        root = ET.fromstring(xml)
        require(
            root.findtext("name") == self.name and root.findtext("uuid") == self.uuid,
            "The definition belongs to another guest",
        )
        require(
            root.find("os/nvram") is None and root.find("devices/tpm") is None,
            "the guest keeps UEFI variables or a TPM outside its folder (Windows); this teardown does not remove those",
        )
        attached = [
            (item.get("type"), item.find("source").get("network") if item.find("source") is not None else None)
            for item in root.findall("devices/interface")
        ]
        network = self.want["network"]
        require(attached == [("network", network)], f"the guest is not on the network {network} alone: {attached}")
        disks = [item for item in root.findall("devices/disk") if item.get("device", "disk") not in ("cdrom", "floppy")]
        require(len(disks) == 1 and disks[0].get("type") == "file", "Expected one disk that is a file")
        source = disks[0].find("source")
        disk = Path(source.get("file", "") if source is not None else "")
        require(disk.parent == self.directory, f"the guest's disk {disk} is not in its own folder {self.directory}")
        return disk

    def check_saved_states(self):
        info = self.virsh("dominfo", self.uuid)
        require(re.search(r"^Persistent:\s+yes$", info, re.M), "the guest has no saved definition")
        require(re.search(r"^Managed save:\s+no$", info, re.M), "the guest has a saved state (virsh managedsave)")
        for kind in ("snapshot", "checkpoint"):
            found = self.names(f"{kind}-list", self.uuid, "--name")
            require(not found, f"the guest has {kind}s: {', '.join(found)}")

    def check_others(self):
        """No other guest uses a file of this folder (a second disk, or a disk that builds on this one)."""
        for other in self.names("list", "--all", "--uuid"):
            if other == self.uuid:
                continue
            for definition in ((), ("--inactive",)):
                require(
                    f"{self.directory}/" not in self.virsh("dumpxml", other, *definition),
                    f"the guest {other} uses files in {self.directory}",
                )

    def files(self, disk):
        """The files to delete. Anything else in the folder stops the teardown, with a list."""
        if not os.path.lexists(self.directory):
            return []
        meta = self.directory.lstat()
        require(
            stat.S_ISDIR(meta.st_mode)
            and meta.st_uid == os.geteuid()
            and not meta.st_mode & 0o022
            and self.directory.resolve(strict=True) == self.directory,
            f"{self.directory} is not a folder only root can change",
        )
        known = {disk.name, *FIRST_BOOT}
        found = sorted(self.directory.iterdir())
        other = [entry.name for entry in found if entry.name not in known]
        require(not other, f"{self.directory} also holds {', '.join(other)}; look at it before the guest is removed")
        for entry in found:
            meta = entry.lstat()
            require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1, f"{entry} is a link or not a plain file")
        return [str(entry) for entry in found]

    def pools(self):
        active = self.names("pool-list", "--name")
        saved = self.names("pool-list", "--all", "--persistent", "--name")
        found = []
        for name in self.names("pool-list", "--all", "--name"):
            root = ET.fromstring(self.virsh("pool-dumpxml", name))
            if root.findtext("target/path") == str(self.directory):
                require(root.get("type") == "dir", f"the storage pool {name} is not a plain folder")
                found.append({"name": name, "active": name in active, "persistent": name in saved})
        return found

    def look(self):
        self.check_request()
        defined = self.is_defined()
        self.check_network()
        result = {"state": "absent", "definition_sha256": "", "directory": False, "files": [], "pools": self.pools()}
        if not defined:
            exists = os.path.lexists(self.directory)
            holds = ", ".join(sorted(os.listdir(self.directory))) if self.directory.is_dir() else ""
            require(
                not exists,
                f"no guest {self.name} is defined, but {self.directory} exists (it holds: {holds or 'nothing'}); "
                "nothing proves whose it is",
            )
            return result
        self.check_saved_states()
        self.check_others()
        xml = self.virsh("dumpxml", "--inactive", self.uuid)
        disk = self.check_definition(xml)
        state = self.virsh("domstate", self.uuid)
        require(state in ("running", "shut off"), f"the guest is in state '{state}'")
        return {
            **result,
            "state": state,
            "definition_sha256": hashlib.sha256(xml.encode()).hexdigest(),
            "files": self.files(disk),
            "directory": os.path.lexists(self.directory),
        }


if __name__ == "__main__":
    try:
        print(json.dumps(Guest(json.loads(sys.argv[1])).look()))
    except (KeyError, ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        sys.exit(f"Guest teardown refused: {error}")
