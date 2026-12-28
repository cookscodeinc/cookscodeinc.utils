#!/usr/bin/python3
# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Remember the egress proxy's networks on the host, one file per network, so every caller of the role manages only
its own networks and the proxy's configuration is always written from all of them.

Usage: egress_proxy_networks.py DIR SQUID_CONF GUARDS_UNIT record|forget   (networks as a JSON list on stdin)

record: write DIR/<name>.json for each network given (replacing that network only).
forget: delete DIR/<name>.json for each network given.
Before either, when DIR does not exist yet, it is created from what an earlier version of the role wrote: the
network blocks in SQUID_CONF and the ExecStart lines of GUARDS_UNIT, so networks set up before this change stay.

Output is one JSON line: {"changed": bool, "migrated": [names], "networks": [every network on record, by name]}.
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

NAME = re.compile(r"[a-z0-9_]{1,32}")
KEYS = {"name", "listen_address", "port", "clients", "allowed_domains", "plain_http", "bridge", "guard_table"}


def require(value: object, message: str) -> None:
    if not value:
        raise ValueError(message)


def clean(network: dict[str, Any]) -> dict[str, Any]:
    """One network with only the known keys, the port as a number, and a checked name."""
    require(isinstance(network, dict), "a network must be a mapping")
    require(NAME.fullmatch(str(network.get("name", ""))), f"bad network name: {network.get('name')!r}")
    kept = {key: network[key] for key in sorted(KEYS) if key in network}
    kept["port"] = int(kept.get("port", 3128))
    return kept


def from_earlier_version(squid_conf: Path, guards_unit: Path) -> list[dict[str, Any]]:
    """The networks an earlier version of the role wrote into the Squid configuration and the guards service."""
    if not squid_conf.is_file():
        return []
    text = squid_conf.read_text(encoding="utf-8")
    if "role cookscodeinc.utils.egress_proxy" not in text:
        return []
    found: dict[str, dict[str, Any]] = {}
    for match in re.finditer(r"^http_port (\S+):(\d+) name=([a-z0-9_]{1,32})$", text, re.MULTILINE):
        address, port, name = match.groups()
        clients = re.search(rf"^acl {name}_clients src (.+)$", text, re.MULTILINE)
        domains = re.search(rf"^acl {name}_domains dstdomain (.+)$", text, re.MULTILINE)
        require(clients and domains, f"{squid_conf}: the network {name} has no clients or domains line")
        assert clients and domains
        found[name] = {
            "name": name,
            "listen_address": address,
            "port": int(port),
            "clients": clients.group(1).split(),
            "allowed_domains": domains.group(1).split(),
        }
    if guards_unit.is_file():
        for line in guards_unit.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            # ExecStart=/usr/bin/python3 -I HELPER NAME TABLE BRIDGE HOST GUEST PORT apply
            if line.startswith("ExecStart=") and len(parts) == 10 and parts[-1] == "apply" and parts[3] in found:
                found[parts[3]]["guard_table"] = parts[4]
                found[parts[3]]["bridge"] = parts[5]
    return [found[name] for name in sorted(found)]


def write(path: Path, network: dict[str, Any]) -> bool:
    content = json.dumps(network, indent=2, sort_keys=True) + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == content:
        return False
    temporary = path.with_suffix(".tmp")
    temporary.write_text(content, encoding="utf-8")
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    return True


def main(argv: list[str], given: str) -> dict[str, Any]:
    require(len(argv) == 4, "usage: DIR SQUID_CONF GUARDS_UNIT record|forget")
    directory, squid_conf, guards_unit, action = Path(argv[0]), Path(argv[1]), Path(argv[2]), argv[3]
    require(action in ("record", "forget"), "bad action")
    require(directory.is_absolute() and str(directory).startswith("/etc/"), "the folder must be under /etc")
    networks = [clean(network) for network in json.loads(given or "[]")]
    names = [network["name"] for network in networks]
    require(len(names) == len(set(names)), "a network is listed twice")
    changed = False
    migrated: list[str] = []
    if not directory.is_dir():
        earlier = from_earlier_version(squid_conf, guards_unit)
        directory.mkdir(mode=0o700, parents=True)
        for network in earlier:
            write(directory / f"{network['name']}.json", clean(network))
            migrated.append(network["name"])
        changed = True
    for network in networks:
        path = directory / f"{network['name']}.json"
        if action == "record":
            # A record without the key is older than it and keeps plain http until its own caller comes again.
            changed = write(path, {"plain_http": False, **network}) or changed
        elif path.is_file():
            path.unlink()
            changed = True
    recorded = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(directory.glob("*.json"))]
    return {"changed": changed, "migrated": migrated, "networks": recorded}


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:], sys.stdin.read())))
    except (ValueError, OSError, json.JSONDecodeError) as error:
        print(json.dumps({"failed": True, "msg": str(error)}))
        sys.exit(1)
