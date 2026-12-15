# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""roles/egress_proxy: the Squid configuration lets each guarded network reach only its own domains, through its
own listener, and refuses everything else."""

import re
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

ROLE = Path(__file__).resolve().parents[1] / "roles/egress_proxy"
NETWORKS = [
    {
        "name": "agent_windows",
        "listen_address": "192.0.2.113",
        "port": 3128,
        "clients": ["192.0.2.114/32"],
        "allowed_domains": [".windowsupdate.com", ".update.microsoft.com"],
    },
    {
        "name": "other",
        "listen_address": "192.0.2.129",
        "clients": ["192.0.2.130/32"],
        "allowed_domains": ["example.org"],
    },
]


def config() -> list[str]:
    env = Environment(undefined=StrictUndefined)
    text = env.from_string((ROLE / "templates/squid.conf.j2").read_text()).render(
        ansible_managed="managed",
        egress_proxy_networks=NETWORKS,
        egress_proxy_cache_dir="/var/spool/squid",
        egress_proxy_cache_size_mb=20480,
    )
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def test_listens_only_on_each_bridge_address() -> None:
    ports = [line for line in config() if line.startswith("http_port")]
    assert ports == [
        "http_port 192.0.2.113:3128 name=agent_windows",
        "http_port 192.0.2.129:3128 name=other",
    ]


def test_each_network_reaches_only_its_domains_and_everything_else_is_refused() -> None:
    lines = config()
    allows = [line for line in lines if line.startswith("http_access allow")]
    assert allows == [
        "http_access allow agent_windows_port agent_windows_clients agent_windows_domains",
        "http_access allow other_port other_clients other_domains",
    ]
    access = [line for line in lines if line.startswith("http_access")]
    assert access[:3] == [
        "http_access deny !Safe_ports",
        "http_access deny CONNECT !SSL_ports",
        "http_access deny manager",
    ]
    assert access[-1] == "http_access deny all"
    assert (
        "acl agent_windows_domains dstdomain .windowsupdate.com .update.microsoft.com"
        in lines
    )
    assert "acl SSL_ports port 443" in lines and "acl Safe_ports port 80 443" in lines


def test_guest_addresses_are_not_passed_on() -> None:
    assert {"via off", "forwarded_for delete"} <= set(config())


def test_inputs_are_checked_and_the_config_is_parsed_before_use() -> None:
    install = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    rules = " ".join(install[0]["ansible.builtin.assert"]["that"])
    assert "not in ['0.0.0.0', '127.0.0.1']" in rules and "| int > 1024" in rules
    template = next(t for t in install if "ansible.builtin.template" in t)
    assert template["ansible.builtin.template"]["validate"] == "squid -k parse -f %s"


def test_one_package_per_os_family_rectified_in_vars_main() -> None:
    for family in ("debian", "redhat", "archlinux"):
        values = yaml.safe_load((ROLE / f"vars/{family}.yml").read_text())
        assert values["egress_proxy_os_pkg_names"] == ["squid"]
    main = (ROLE / "vars/main.yml").read_text()
    assert re.search(r"_egress_proxy_pkg_names_override", main)
