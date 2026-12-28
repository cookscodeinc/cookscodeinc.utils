#!/usr/bin/python3
# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reconcile exactly two tagged nftables exceptions in a guarded guest network's guard table so its guest can reach
the egress proxy (modelled on the CI package proxy guard in cookscodeinc.docker.forgejo, but for any network).

It requires the guard table made by cookscodeinc.utils.libvirt_network with its bridge drop rules, then inserts (or
removes) only: guest -> host:PORT (new/established) and host:PORT -> guest (replies). It never touches any other
rule. Output is one JSON line: {"changed": bool, "rules": [...]}.

Usage: egress_proxy_guard.py NAME TABLE BRIDGE HOST GUEST PORT apply|remove|inspect
"""

import ipaddress
import json
import re
import subprocess
import sys
from typing import Any


def run(*args: str) -> str:
    return subprocess.check_output(args, text=True, timeout=20)


def require(value: object, message: str) -> None:
    if not value:
        raise ValueError(message)


def rules(table: str) -> list[dict[str, Any]]:
    data = json.loads(run("nft", "-j", "list", "table", "inet", table))
    return [item["rule"] for item in data["nftables"] if "rule" in item]


def tagged(table: str, tags: dict[str, str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for rule in rules(table):
        for chain, tag in tags.items():
            if rule.get("chain") == chain and rule.get("comment") == tag:
                found[chain] = rule["handle"]
    return found


def main(argv: list[str]) -> dict[str, Any]:
    name, table, bridge, host, guest, port, action = argv
    require(re.fullmatch(r"[a-z0-9_]{1,32}", name), "bad name")
    require(
        re.fullmatch(r"cookscodeinc(_[a-z]{1,12})?_guard(_[a-z0-9_]{1,15})?", table),
        "not a cookscodeinc guard table",
    )
    require(
        re.fullmatch(r"virbr-[a-z0-9][a-z0-9-]{0,8}", bridge), "not a guarded bridge"
    )
    ipaddress.IPv4Address(host)
    ipaddress.IPv4Address(guest)
    require(1024 < int(port) < 65536, "bad port")
    require(action in ("apply", "remove", "inspect"), "bad action")
    tags = {
        "input": f"egress-proxy-{name}-request",
        "output": f"egress-proxy-{name}-reply",
    }
    listed = run("nft", "list", "table", "inet", table)
    for chain, direction in (("input", "iifname"), ("output", "oifname")):
        require(
            f'{direction} "{bridge}" drop' in listed,
            f"guard {chain} drop rule for {bridge} missing",
        )
    present = tagged(table, tags)
    changed = False
    if action == "apply":
        wanted = {
            "input": f'iifname "{bridge}" ip saddr {guest} ip daddr {host} tcp dport {port} '
            f"ct state {{ new, established }} accept",
            "output": f'oifname "{bridge}" ip saddr {host} ip daddr {guest} tcp sport {port} ct state established accept',
        }
        for chain, rule in wanted.items():
            if chain not in present:
                run(
                    "nft",
                    "insert",
                    "rule",
                    "inet",
                    table,
                    chain,
                    *rule.split(),
                    "comment",
                    f'"{tags[chain]}"',
                )
                changed = True
    elif action == "remove":
        for chain, handle in present.items():
            run("nft", "delete", "rule", "inet", table, chain, "handle", str(handle))
            changed = True
    return {"changed": changed, "rules": sorted(tagged(table, tags))}


if __name__ == "__main__":
    try:
        print(json.dumps(main(sys.argv[1:])))
    except (ValueError, subprocess.CalledProcessError, KeyError) as error:
        print(json.dumps({"failed": True, "msg": str(error)}))
        sys.exit(1)
