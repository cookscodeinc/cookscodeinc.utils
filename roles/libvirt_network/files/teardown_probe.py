# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Look at a network before it is removed. Changes nothing; refuses a network that is not the expected one.

Usage: teardown_probe.py JSON

JSON: uri, name, uuid, host_uuid, bridge, subnet, table (its guard), guard_dir (what the state persist saved).

Prints JSON: active, defined (it has a permanent definition), guard (its table is loaded), recorded (it is in
networks.json), saved (full paths of its saved guard and definition, those that exist), kept (networks.json without this
network), present (anything of the above is left), guests (those still defined on it), guard_tags (comments of the
rules a proxy or relay still has in its guard) and addresses.
"""

import ipaddress
import json
import os
import re
import stat
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def run(*args):
    return subprocess.check_output(args, text=True, timeout=30, env={**os.environ, "LC_ALL": "C"}).strip()


class Network:
    def __init__(self, want):
        self.want = want
        self.name, self.bridge, self.table = want["name"], want["bridge"], want["table"]

    def virsh(self, *args):
        return run("virsh", "-r", "-c", self.want["uri"], *args)

    def names(self, *args):
        return [line.strip() for line in self.virsh(*args).splitlines() if line.strip()]

    def check_request(self):
        for key in ("uuid", "host_uuid"):
            require(str(uuid.UUID(self.want[key])) == self.want[key], f"{key} is not a UUID in its usual form")
        require(
            re.fullmatch(re.escape(self.want.get("name_prefix", "vm-")) + r"[a-z0-9][a-z0-9-]{0,35}", self.name)
            and re.fullmatch(r"virbr-[a-z0-9][a-z0-9-]{0,8}", self.bridge)
            and re.fullmatch(r"cookscodeinc(_[a-z]{1,12})?_guard_" + self.bridge.replace("-", "_"), self.table),
            "the name, bridge and guard are not those of this role's network",
        )
        host = ET.fromstring(self.virsh("capabilities")).findtext("host/uuid")
        require(host == self.want["host_uuid"], f"this is the host {host}, not {self.want['host_uuid']}")

    def addresses(self):
        net = ipaddress.IPv4Network(self.want["subnet"])
        require(net.prefixlen == 28, "the subnet is not a /28")
        return {"host": str(net.network_address + 1), "guest": str(net.network_address + 2), "prefix": 28}

    def check_networks(self):
        """The name belongs to the expected UUID and bridge, and nothing else uses either."""
        for entry in self.names("net-list", "--all", "--name"):
            root = ET.fromstring(self.virsh("net-dumpxml", entry))
            found, bridges = root.findtext("uuid"), [item.get("name") for item in root.findall("bridge")]
            if entry == self.name:
                require(found == self.want["uuid"], f"{entry} is another network ({found}), not {self.want['uuid']}")
                require(bridges == [self.bridge], f"{entry} is on {bridges}, not on {self.bridge}")
            else:
                require(found != self.want["uuid"], f"the network {found} is named {entry}, not {self.name}")
                require(self.bridge not in bridges, f"the network {entry} also uses {self.bridge}")

    def guests(self):
        """Every guest with an interface on the network or its bridge, in its running or its saved definition."""
        guests = []
        for guest in self.names("list", "--all", "--name"):
            for definition in ((), ("--inactive",)):
                root = ET.fromstring(self.virsh("dumpxml", guest, *definition))
                if any(
                    source.get("network") == self.name or source.get("bridge") == self.bridge
                    for source in root.findall("devices/interface/source")
                ):
                    guests.append(guest)
                    break
        return guests

    def guard(self):
        """Whether the guard is loaded, and the comments of the tagged rules in it."""
        listed = json.loads(run("nft", "-j", "list", "tables"))["nftables"]
        tables = [item["table"] for item in listed if "table" in item]
        found = [item.get("family") for item in tables if item.get("name") == self.table]
        if not found:
            return False, []
        require(found == ["inet"], f"{self.table} is not one inet table: {found}")
        content = json.loads(run("nft", "-j", "list", "table", "inet", self.table))["nftables"]
        return True, sorted({item["rule"]["comment"] for item in content if item.get("rule", {}).get("comment")})

    def saved(self):
        """What the state persist wrote for this network, checked against it: files, whether it is recorded, the rest."""
        folder = Path(self.want["guard_dir"])
        guard, definition = folder / f"{self.table}.nft", folder / f"{self.name}.xml"
        files = [path for path in (guard, definition) if os.path.lexists(path)]
        for path in files:
            require(stat.S_ISREG(path.lstat().st_mode), f"{path} is not a plain file")
        if definition in files:
            found = ET.fromstring(definition.read_text(encoding="utf-8")).findtext("uuid")
            require(found == self.want["uuid"], f"{definition} was saved for another network ({found})")
        record = folder / "networks.json"
        networks = json.loads(record.read_text(encoding="utf-8")) if record.exists() else {}
        mine = networks.pop(self.name, None)
        expected = {"bridge": self.bridge, "table": self.table}
        require(mine in (None, expected), f"{record} has other values for {self.name}: {mine}")
        shared = [name for name, entry in networks.items() if set(entry.values()) & set(expected.values())]
        require(not shared, f"{record} gives {', '.join(shared)} the same bridge or guard")
        return [str(path) for path in files], mine is not None, networks

    def look(self):
        self.check_request()
        addresses = self.addresses()
        self.check_networks()
        files, recorded, kept = self.saved()
        guard, tags = self.guard()
        found = {
            "active": self.name in self.names("net-list", "--name"),
            "defined": self.name in self.names("net-list", "--all", "--persistent", "--name"),
            "guard": guard,
            "recorded": recorded,
            "saved": files,
        }
        return {
            **found,
            "present": any(found.values()),
            "kept": kept,
            "guests": self.guests(),
            "guard_tags": tags,
            "addresses": addresses,
        }


if __name__ == "__main__":
    try:
        print(json.dumps(Network(json.loads(sys.argv[1])).look()))
    except (AttributeError, KeyError, ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        sys.exit(f"Network teardown refused: {error}")
