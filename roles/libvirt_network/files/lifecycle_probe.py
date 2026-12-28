# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only identity and isolation checks for an existing fixture."""

import ipaddress
import json
import re
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET


def run(*args):
    return subprocess.check_output(args, text=True, timeout=30).strip()


def virsh(*args):
    return run("virsh", "-c", "qemu:///system", *args)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_network(root, name, bridge, address, network_uuid):
    require(
        root.tag == "network"
        and root.findtext("name") == name
        and root.findtext("uuid") == network_uuid,
        "Network identity mismatch",
    )
    elements = {element.tag for element in root}
    require(
        not elements - {"name", "uuid", "bridge", "mac", "dns", "ip"},
        "Unexpected network element or forwarding policy",
    )
    # Libvirt adds a live "connections" counter to an active network's XML; it is
    # runtime state, not configuration. At most the one fixture guest may be attached.
    attributes = dict(root.attrib)
    connections = attributes.pop("connections", "0")
    require(
        attributes in ({}, {"ipv6": "no"}) and connections in ("0", "1"),
        "Unexpected network attributes",
    )
    for tag in ("name", "uuid", "bridge", "dns", "ip"):
        require(len(root.findall(tag)) == 1, "Missing or duplicate network element")
    require(len(root.findall("mac")) <= 1, "Duplicate network MAC")
    bridge_settings = root.find("bridge")
    require(
        bridge_settings.attrib == {"name": bridge, "stp": "off", "delay": "0"}
        and len(bridge_settings) == 0,
        "Bridge configuration mismatch",
    )
    dns = root.find("dns")
    require(dns.attrib == {"enable": "no"} and len(dns) == 0, "Unexpected DNS")
    ip = root.find("ip")
    attributes = ip.attrib
    require(
        not set(attributes) - {"address", "family", "prefix", "netmask"}
        and attributes.get("address") == address
        and attributes.get("family", "ipv4") == "ipv4"
        and (
            (attributes.get("prefix") == "28" and "netmask" not in attributes)
            or (
                attributes.get("netmask") == "255.255.255.240"
                and "prefix" not in attributes
            )
        )
        and len(ip) == 0,
        "Network address or service mismatch",
    )


def check_interfaces(root, name, bridge, mac, guest_uuid):
    interfaces = root.findall("./devices/interface")
    authorized = root.findtext("uuid") == guest_uuid
    matches = []
    for interface in interfaces:
        source = interface.find("source")
        address = interface.find("mac")
        attached = source is not None and (
            source.get("network") == name or source.get("bridge") == bridge
        )
        reserved = address is not None and address.get("address", "").lower() == mac
        if attached or reserved:
            require(
                authorized and attached and reserved,
                "Unexpected guest attachment or MAC",
            )
            require(
                interface.get("type") == "network"
                and source.get("network") == name
                and source.get("bridge", bridge) == bridge
                and not set(source.attrib) - {"network", "bridge", "portid"}
                and len(source) == 0
                and len(interface.findall("source")) == 1
                and len(interface.findall("mac")) == 1,
                "Guest network source mismatch",
            )
            matches.append(interface)
    if authorized:
        require(len(matches) == len(interfaces) == 1, "Guest interface mismatch")
    return authorized


def verify_network_inventory(identity, net, host, mode="transient"):
    name, bridge, network_uuid = identity
    active = set(virsh("net-list", "--name").splitlines())
    networks = set(virsh("net-list", "--all", "--name").splitlines())
    persistent = set(virsh("net-list", "--all", "--persistent", "--name").splitlines())
    present = name in active
    if mode == "transient":
        require(
            name not in persistent and present == (name in networks),
            "Network is not transient",
        )
    else:
        # A persistent fixture may also still be the transient network it replaces.
        require(present or name in persistent or name not in networks, "Network state unknown")
    defined = name in persistent
    for entry in sorted(networks):
        root = ET.fromstring(virsh("net-dumpxml", entry))
        if entry == name:
            verify_network(root, name, bridge, host, network_uuid)
        else:
            require(root.findtext("uuid") != network_uuid, "Network UUID collision")
            require(
                all(item.get("name") != bridge for item in root.findall("bridge")),
                "Bridge reservation collision",
            )
            for item in root.findall("ip"):
                if item.get("family", "ipv4") == "ipv4":
                    mask = item.get("prefix") or item.get("netmask")
                    other = ipaddress.IPv4Network(
                        f"{item.get('address')}/{mask}", strict=False
                    )
                    require(not net.overlaps(other), "Network subnet collision")
    return present, defined


def verify_guest_inventory(name, bridge, mac, guest_uuid, mode="transient"):
    found = []
    running = False
    domains = set(virsh("list", "--all", "--name").splitlines())
    saved = set(virsh("list", "--all", "--persistent", "--name").splitlines())
    autostart = set(virsh("list", "--all", "--autostart", "--name").splitlines())
    require(
        saved <= domains and autostart <= saved,
        "Guest inventory changed during inspection",
    )
    for domain in sorted(domains):
        root = ET.fromstring(virsh("dumpxml", domain))
        live_authorized = check_interfaces(root, name, bridge, mac, guest_uuid)
        if domain in saved:
            inactive = ET.fromstring(virsh("dumpxml", domain, "--inactive"))
            require(
                live_authorized
                == check_interfaces(inactive, name, bridge, mac, guest_uuid),
                "Guest identity drift between definitions",
            )
        if live_authorized:
            require(
                domain in saved and (mode == "persistent" or domain not in autostart),
                "Unexpected guest persistence or autostart",
            )
            found.append(domain)
            autostarted = domain in autostart
            running = virsh("domstate", domain) != "shut off"
    require(len(found) == 1, "Expected exactly one existing guest")
    return found[0], running, autostarted


def verify_bridge(bridge, present, domain, running):
    links = json.loads(run("ip", "-j", "-d", "link", "show"))
    bridges = [item for item in links if item.get("ifname") == bridge]
    require(len(bridges) == int(present), "Bridge presence mismatch")
    if present:
        require(
            bridges[0].get("linkinfo", {}).get("info_kind") == "bridge",
            "Expected a Linux bridge",
        )
        ports = json.loads(run("ip", "-j", "link", "show", "master", bridge))
        if not running:
            require(not ports, "Stopped fixture bridge has an attached port")
        else:
            target = ET.fromstring(virsh("dumpxml", domain)).find(
                "./devices/interface/target"
            )
            require(
                target is not None
                and bool(target.get("dev"))
                and [item.get("ifname") for item in ports] == [target.get("dev")],
                "Unexpected active bridge ports",
            )


def verify_host_addresses(bridge, present, net, host):
    actual = []
    for link in json.loads(run("ip", "-j", "-4", "address", "show")):
        for addr in link.get("addr_info", []):
            if link.get("ifname") == bridge:
                actual.append((addr["local"], addr["prefixlen"]))
            else:
                other = ipaddress.IPv4Network(
                    f"{addr['local']}/{addr['prefixlen']}", strict=False
                )
                require(not net.overlaps(other), "Host address collision")
    require(actual == ([(host, 28)] if present else []), "Unexpected bridge addresses")
    for route in json.loads(run("ip", "-j", "-4", "route", "show", "table", "all")):
        if route.get("dev") != bridge and route.get("dst", "default") != "default":
            require(
                not net.overlaps(ipaddress.IPv4Network(route["dst"], strict=False)),
                "Host route collision",
            )


def read_ipv6_disabled(bridge, present):
    ipv6_disabled = False
    if present:
        ipv6 = json.loads(run("ip", "-j", "-6", "address", "show", "dev", bridge))
        ipv6_disabled = run(
            "sysctl", "-n", f"net.ipv6.conf.{bridge}.disable_ipv6"
        ) == "1" and not any(item.get("addr_info") for item in ipv6)
    return ipv6_disabled


def network_autostart(name):
    info = dict(
        line.split(":", 1) for line in virsh("net-info", name).splitlines() if ":" in line
    )
    return info.get("Autostart", "").strip() == "yes"


def read_guard_exists(table):
    tables = json.loads(run("nft", "-j", "list", "tables"))["nftables"]
    guards = [
        item["table"] for item in tables if item.get("table", {}).get("name") == table
    ]
    require(
        not guards or (len(guards) == 1 and guards[0]["family"] == "inet"),
        "Guard identity mismatch",
    )
    return bool(guards)


def probe(argv):
    require(len(argv) in (8, 9, 10), "Unexpected arguments")
    mode = argv[8] if len(argv) > 8 else "transient"
    prefix = argv[9] if len(argv) > 9 else "vm-"
    require(mode in ("transient", "persistent"), "Unexpected arguments")
    name, bridge, subnet, mac, network_uuid, host_uuid, guest_uuid, table = argv[:8]
    require(
        re.fullmatch(re.escape(prefix) + r"[a-z0-9][a-z0-9-]{0,35}", name)
        and re.fullmatch(r"virbr-[a-z0-9][a-z0-9-]{0,8}", bridge)
        and re.fullmatch(r"52:54:00(:[0-9a-f]{2}){3}", mac)
        and re.fullmatch(r"cookscodeinc(_[a-z]{1,12})?_guard_" + bridge.replace("-", "_"), table),
        "Unapproved fixture identity format",
    )
    for value in (network_uuid, host_uuid, guest_uuid):
        require(str(uuid.UUID(value)) == value, "Invalid expected UUID")
    require(
        ET.fromstring(virsh("capabilities")).findtext("host/uuid") == host_uuid,
        "Host UUID mismatch",
    )
    net = ipaddress.IPv4Network(subnet)
    require(
        net.prefixlen == 28
        and any(
            net.subnet_of(ipaddress.IPv4Network(item))
            for item in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ),
        "Require private /28",
    )
    host = str(net.network_address + 1)
    guest = str(net.network_address + 2)
    present, defined = verify_network_inventory((name, bridge, network_uuid), net, host, mode)
    domain, running, autostarted = verify_guest_inventory(name, bridge, mac, guest_uuid, mode)
    verify_bridge(bridge, present, domain, running)
    verify_host_addresses(bridge, present, net, host)
    ipv6_disabled = read_ipv6_disabled(bridge, present)
    guard = read_guard_exists(table)
    require(
        not running or (present and guard and ipv6_disabled),
        "Running guest lacks containment",
    )
    return {
        "present": present,
        "running": running,
        "guard": guard,
        "ipv6_disabled": ipv6_disabled,
        "persistent": defined,
        "autostart": defined and network_autostart(name),
        "guest_autostart": autostarted,
        "addresses": {"host": host, "guest": guest, "prefix": 28},
    }


if __name__ == "__main__":
    try:
        print(json.dumps(probe(sys.argv[1:])))
    except (ValueError, ET.ParseError, subprocess.SubprocessError, KeyError) as error:
        sys.exit(f"Fixture lifecycle probe refused: {error}")
