# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""roles/egress_proxy: the Squid configuration lets each guarded network reach only its own domains, through its
own listener, and refuses everything else."""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml
from ansible.plugins.test.core import TestModule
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


GUARD = ROLE / "files/egress_proxy_guard.py"
LISTED = 'table inet T {\n chain input {\n  iifname "virbr-windows" drop\n }\n chain output {\n  oifname "virbr-windows" drop\n }\n}'


def run_guard(
    action: str, existing: list[dict], monkeypatch
) -> tuple[dict, list[list[str]]]:
    spec = importlib.util.spec_from_file_location("egress_proxy_guard", GUARD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls: list[list[str]] = []

    def fake(*args: str) -> str:
        calls.append(list(args))
        if args[:2] == ("nft", "-j"):
            return json.dumps({"nftables": [{"rule": r} for r in existing]})
        if args[:2] == ("nft", "list"):
            return LISTED
        return ""

    monkeypatch.setattr(module, "run", fake)
    argv = ["agent_windows", "cookscodeinc_agent_guard_virbr_windows", "virbr-windows"]
    result = module.main([*argv, "192.0.2.113", "192.0.2.114", "3128", action])
    return result, calls


def test_guard_inserts_exactly_two_tagged_rules(monkeypatch) -> None:
    result, calls = run_guard("apply", [], monkeypatch)
    inserts = [c for c in calls if c[:2] == ["nft", "insert"]]
    assert result["changed"] is True and len(inserts) == 2
    joined = [" ".join(c) for c in inserts]
    assert any(
        'input iifname "virbr-windows"' in j and "tcp dport 3128" in j for j in joined
    )
    assert any(
        'output oifname "virbr-windows"' in j and "tcp sport 3128" in j for j in joined
    )
    assert all('"egress-proxy-agent_windows-' in j for j in joined)


def test_guard_is_idempotent_and_removes_only_its_rules(monkeypatch) -> None:
    mine = [
        {
            "chain": "input",
            "comment": "egress-proxy-agent_windows-request",
            "handle": 7,
        },
        {"chain": "output", "comment": "egress-proxy-agent_windows-reply", "handle": 8},
        {"chain": "input", "comment": "forgejo-ci-relay", "handle": 3},
    ]
    result, calls = run_guard("apply", mine, monkeypatch)
    assert result["changed"] is False and not [
        c for c in calls if c[1] in ("insert", "delete")
    ]
    result, calls = run_guard("remove", mine, monkeypatch)
    deletes = [c for c in calls if c[:2] == ["nft", "delete"]]
    assert sorted(c[-1] for c in deletes) == ["7", "8"]


def test_guard_refuses_non_agent_tables() -> None:
    out = subprocess.run(
        [
            sys.executable,
            str(GUARD),
            "x",
            "filter",
            "eth0",
            "10.0.0.1",
            "10.0.0.2",
            "3128",
            "apply",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert out.returncode == 1 and "failed" in out.stdout


def test_boot_service_reapplies_after_the_saved_guards() -> None:
    env = Environment(undefined=StrictUndefined)
    env.filters["regex_replace"] = lambda value, pattern, repl="": re.sub(
        pattern, repl, value
    )
    networks = [
        {
            **NETWORKS[0],
            "bridge": "virbr-windows",
            "guard_table": "cookscodeinc_agent_guard_virbr_windows",
        }
    ]
    text = env.from_string(
        (ROLE / "templates/egress-proxy-guards.service.j2").read_text()
    ).render(
        ansible_managed="m",
        egress_proxy_networks=networks,
        egress_proxy_guard_helper="/h.py",
    )
    assert "After=cookscodeinc-agent-guards.service" in text
    assert "virbr-windows 192.0.2.113 192.0.2.114 3128 apply" in text


def _input_checks_pass(network: dict) -> bool:
    """Evaluate the role's input assertion with Ansible's own match/search tests."""
    task = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())[0]
    env = Environment(undefined=StrictUndefined)
    env.tests.update(TestModule().tests())
    variables = {"egress_proxy_networks": [network], "egress_proxy_network": network}
    return all(
        env.from_string("{{ (" + condition + ") | string }}").render(variables)
        == "True"
        for condition in task["ansible.builtin.assert"]["that"]
    )


def test_the_guarded_windows_network_passes_the_input_checks() -> None:
    """The exact network of the first example-vm run (2026-12-15), refused by is match('/32$')."""
    network = {
        "name": "agent_windows",
        "listen_address": "192.0.2.113",
        "port": 3128,
        "clients": ["192.0.2.114/32"],
        "allowed_domains": [".windowsupdate.com", ".update.microsoft.com"],
        "bridge": "virbr-windows",
        "guard_table": "cookscodeinc_agent_guard_virbr_windows",
    }
    assert _input_checks_pass(network)
    assert not _input_checks_pass({**network, "clients": ["192.0.2.112/28"]})
    assert not _input_checks_pass({**network, "listen_address": "0.0.0.0"})
