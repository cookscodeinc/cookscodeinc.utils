# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""roles/egress_proxy: the Squid configuration lets each guarded network reach only its own domains, through its
own listener, and refuses everything else."""

import importlib.util
import ipaddress
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from ansible.plugins.test.core import TestModule
from jinja2 import Environment, StrictUndefined

ROLE = Path(__file__).resolve().parents[1] / "roles/egress_proxy"
NETWORKS = [
    {
        "name": "agent_windows",
        "listen_address": "192.168.100.113",
        "port": 3128,
        "clients": ["192.168.100.114/32"],
        "allowed_domains": [".windowsupdate.com", ".update.microsoft.com"],
        "plain_http": True,
    },
    {
        "name": "other",
        "listen_address": "192.168.100.129",
        "clients": ["192.168.100.130/32"],
        "allowed_domains": ["example.org"],
        "plain_http": False,
    },
]
VARS = yaml.safe_load((ROLE / "vars/main.yml").read_text())
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())


def written(networks: list[dict], **given: object) -> str:
    """squid.conf as the role writes it, with its own defaults."""
    values = {
        name: value for name, value in DEFAULTS.items() if name != "egress_proxy_networks"
    }
    values["egress_proxy_private_addresses"] = VARS["egress_proxy_private_addresses"]
    values |= {
        "ansible_managed": "managed",
        "egress_proxy_all_networks": networks,
        "egress_proxy_cache_dir": "/var/spool/squid",
    }
    env = Environment(undefined=StrictUndefined, trim_blocks=True)
    return env.from_string((ROLE / "templates/squid.conf.j2").read_text()).render(
        **(values | given)
    )


def config(**given: object) -> list[str]:
    lines = written(NETWORKS, **given).splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def test_listens_only_on_each_bridge_address() -> None:
    ports = [line for line in config() if line.startswith("http_port")]
    assert ports == [
        "http_port 192.168.100.113:3128 name=agent_windows",
        "http_port 192.168.100.129:3128 name=other",
    ]


def test_each_network_reaches_only_its_domains_and_everything_else_is_refused() -> None:
    lines = config()
    allows = [line for line in lines if line.startswith("http_access allow")]
    assert allows == [
        "http_access allow agent_windows_port agent_windows_clients agent_windows_domains",
        "http_access allow CONNECT other_port other_clients other_domains",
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


def test_a_name_that_leads_to_a_private_address_is_refused_before_anything_is_allowed() -> None:
    lines = config()
    # Right before the network's own allow line, and behind its domains: a name that is not listed is never looked up.
    for name in ("agent_windows", "other"):
        who = f"{name}_port {name}_clients {name}_domains"
        refused = lines.index(f"http_access deny {who} private_addresses")
        assert lines[refused + 1] in (f"http_access allow {who}", f"http_access allow CONNECT {who}")
    looked_up = [line for line in lines if line.startswith("http_access") and "private_addresses" in line]
    assert len(looked_up) == 2
    (listed,) = [line.split()[3:] for line in lines if line.startswith("acl private_addresses dst ")]
    ranges = [ipaddress.ip_network(one) for one in listed]
    for address in (
        "127.0.0.1", "10.11.12.13", "172.31.255.1", "192.168.100.113", "169.254.169.254", "100.64.0.1", "0.0.0.0",
        "::1", "fe80::1", "fd00::1", "64:ff9b::a0b:c0d", "224.0.0.1", "255.255.255.255",
    ):  # fmt: skip
        assert any(ipaddress.ip_address(address) in one for one in ranges if one.version == ipaddress.ip_address(address).version), address
    for address in ("151.101.0.223", "185.125.190.36", "2a04:4e42::223"):
        assert not any(ipaddress.ip_address(address) in one for one in ranges if one.version == ipaddress.ip_address(address).version), address


def test_a_range_can_be_allowed_all_the_same() -> None:
    lines = config(egress_proxy_allowed_private_addresses=["192.168.100.10/32", "10.1.0.0/16"])
    assert "acl allowed_private_addresses dst 192.168.100.10/32 10.1.0.0/16" in lines
    refused = [line for line in lines if line.startswith("http_access") and "private_addresses" in line]
    assert len(refused) == 2
    assert all(line.endswith("_domains private_addresses !allowed_private_addresses") for line in refused)
    assert not any("allowed_private" in line for line in config())


def test_the_limits_have_the_values_of_the_settings() -> None:
    lines = config()
    assert "acl too_many_connections maxconn 64" in lines and "read_timeout 300 seconds" in lines
    first_allow = min(i for i, line in enumerate(lines) if line.startswith("http_access allow"))
    assert lines.index("http_access deny too_many_connections") < first_allow
    assert "read_timeout 20 seconds" in config(egress_proxy_idle_timeout=20)


def test_http_on_port_80_only_where_a_network_asks_for_it(tmp_path) -> None:
    plain = {key: value for key, value in NETWORKS[1].items() if key != "plain_http"}
    # A caller that does not name it gets https only. A record from before the setting keeps http.
    (new,) = record(tmp_path, [plain])["networks"]
    assert new["plain_http"] is False
    assert "http_access allow CONNECT other_port" in written([new])
    assert "http_access allow other_port" in written([plain])


def test_guest_addresses_are_not_passed_on() -> None:
    assert {"via off", "forwarded_for delete"} <= set(config())


def test_inputs_are_checked_and_the_config_is_parsed_before_use() -> None:
    install = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    limits, networks = (
        " ".join(task["ansible.builtin.assert"]["that"]) for task in install[:2]
    )
    assert "egress_proxy_max_connections | int > 0" in limits
    assert "egress_proxy_allowed_private_addresses" in limits
    rules = networks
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
    result = module.main([*argv, "192.168.100.113", "192.168.100.114", "3128", action])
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
            "10.99.0.1",
            "10.99.0.2",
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
        egress_proxy_all_networks=networks,
        egress_proxy_guard_helper="/h.py",
    )
    assert "After=cookscodeinc-agent-guards.service" in text
    assert "virbr-windows 192.168.100.113 192.168.100.114 3128 apply" in text


def _input_checks_pass(network: dict, **limits: object) -> bool:
    """Evaluate the role's two input assertions with Ansible's own match/search tests."""
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())[:2]
    env = Environment(undefined=StrictUndefined)
    env.tests.update(TestModule().tests())
    given = {"egress_proxy_networks": [network], "egress_proxy_network": network}
    variables = DEFAULTS | given | limits
    return all(
        env.from_string("{{ (" + condition + ") | string }}").render(variables)
        == "True"
        for task in tasks
        for condition in task["ansible.builtin.assert"]["that"]
    )


def test_the_guarded_windows_network_passes_the_input_checks() -> None:
    """The exact network of the first example-vm run (2026-12-15), refused by is match('/32$')."""
    network = {
        "name": "agent_windows",
        "listen_address": "192.168.100.113",
        "port": 3128,
        "clients": ["192.168.100.114/32"],
        "allowed_domains": [".windowsupdate.com", ".update.microsoft.com"],
        "bridge": "virbr-windows",
        "guard_table": "cookscodeinc_agent_guard_virbr_windows",
    }
    assert _input_checks_pass(network)
    ranges = ["192.168.100.10/32", "fd00::/8"]
    assert _input_checks_pass(network, egress_proxy_allowed_private_addresses=ranges)
    for wrong in (
        {"egress_proxy_max_connections": 0},
        {"egress_proxy_idle_timeout": 0},
        {"egress_proxy_allowed_private_addresses": ["mirror.example.org"]},
    ):
        assert not _input_checks_pass(network, **wrong)
    assert not _input_checks_pass({**network, "clients": ["192.168.100.112/28"]})
    assert not _input_checks_pass({**network, "listen_address": "0.0.0.0"})


# --- Networks on record: every caller manages only its own (files/egress_proxy_networks.py) ---

_RECORD_SPEC = importlib.util.spec_from_file_location(
    "egress_proxy_networks", ROLE / "files/egress_proxy_networks.py"
)
assert _RECORD_SPEC and _RECORD_SPEC.loader
RECORD = importlib.util.module_from_spec(_RECORD_SPEC)
_RECORD_SPEC.loader.exec_module(RECORD)

WINDOWS = {
    **NETWORKS[0],
    "bridge": "virbr-windows",
    "guard_table": "cookscodeinc_agent_guard_virbr_windows",
}
UBUNTU = {
    "name": "agent_mcp_test",
    "listen_address": "192.168.100.33",
    "port": 3128,
    "clients": ["192.168.100.34/32"],
    "allowed_domains": ["archive.ubuntu.com", "security.ubuntu.com"],
    "bridge": "virbr-mcptest",
    "guard_table": "cookscodeinc_agent_guard_virbr_mcptest",
}


def record(tmp_path, networks, action="record"):
    """Call the helper the way the role does; the folder check is relaxed to the test folder."""
    args = [
        str(tmp_path / "etc/networks.d"),
        str(tmp_path / "squid.conf"),
        str(tmp_path / "guards.service"),
        action,
    ]
    return RECORD.main(args, json.dumps(networks))


@pytest.fixture(autouse=True)
def _folder_under_tmp(monkeypatch):
    real = RECORD.require

    def relaxed(value, message):
        if message == "the folder must be under /etc":
            return
        real(value, message)

    monkeypatch.setattr(RECORD, "require", relaxed)


def test_two_callers_each_keep_only_their_own_network(tmp_path) -> None:
    first = record(tmp_path, [WINDOWS])
    assert first["changed"] and [n["name"] for n in first["networks"]] == ["agent_windows"]
    second = record(tmp_path, [UBUNTU])
    assert [n["name"] for n in second["networks"]] == ["agent_mcp_test", "agent_windows"]
    again = record(tmp_path, [WINDOWS])
    assert again["changed"] is False
    assert [n["name"] for n in again["networks"]] == ["agent_mcp_test", "agent_windows"]
    changed = record(tmp_path, [{**UBUNTU, "allowed_domains": ["archive.ubuntu.com"]}])
    assert changed["changed"]
    assert changed["networks"][0]["allowed_domains"] == ["archive.ubuntu.com"]
    assert changed["networks"][1] == RECORD.clean(WINDOWS)


def test_forget_removes_one_network_and_leaves_the_rest(tmp_path) -> None:
    record(tmp_path, [WINDOWS])
    record(tmp_path, [UBUNTU])
    left = record(tmp_path, [UBUNTU], "forget")
    assert left["changed"] and [n["name"] for n in left["networks"]] == ["agent_windows"]
    assert record(tmp_path, [UBUNTU], "forget")["changed"] is False
    assert record(tmp_path, [WINDOWS], "forget")["networks"] == []


def test_a_network_set_up_before_this_change_is_carried_over(tmp_path) -> None:
    """The first run after the change must not drop the Windows network when another VM's play runs first."""
    env = Environment(undefined=StrictUndefined)
    env.filters["regex_replace"] = lambda value, pattern, repl="": re.sub(pattern, repl, value)
    (tmp_path / "squid.conf").write_text(
        written([WINDOWS])
    )
    (tmp_path / "guards.service").write_text(
        env.from_string((ROLE / "templates/egress-proxy-guards.service.j2").read_text()).render(
            ansible_managed="m",
            egress_proxy_all_networks=[WINDOWS],
            egress_proxy_guard_helper="/usr/local/libexec/cookscodeinc/egress_proxy_guard.py",
        )
    )
    result = record(tmp_path, [UBUNTU])
    assert result["migrated"] == ["agent_windows"]
    # The one that was carried over has no plain_http: it is from before the setting and keeps http.
    carried = {key: value for key, value in RECORD.clean(WINDOWS).items() if key != "plain_http"}
    assert result["networks"] == [{**RECORD.clean(UBUNTU), "plain_http": False}, carried]
    assert record(tmp_path, [UBUNTU])["migrated"] == []


def test_nothing_is_carried_over_from_a_configuration_the_role_did_not_write(tmp_path) -> None:
    (tmp_path / "squid.conf").write_text("http_port 10.99.0.1:3128 name=someone_else\n")
    assert record(tmp_path, [UBUNTU])["migrated"] == []


def test_records_are_root_only_and_names_are_checked(tmp_path) -> None:
    record(tmp_path, [UBUNTU])
    path = tmp_path / "etc/networks.d/agent_mcp_test.json"
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    assert oct(path.parent.stat().st_mode & 0o777) == "0o700"
    with pytest.raises(ValueError, match="bad network name"):
        record(tmp_path, [{**UBUNTU, "name": "../escape"}])
    with pytest.raises(ValueError, match="listed twice"):
        record(tmp_path, [UBUNTU, UBUNTU])


def test_the_role_writes_its_files_from_every_network_on_record() -> None:
    for template in ("squid.conf.j2", "egress-proxy-guards.service.j2"):
        text = (ROLE / "templates" / template).read_text()
        assert "egress_proxy_all_networks" in text and "in egress_proxy_networks" not in text
    install = (ROLE / "tasks/state/install.yml").read_text()
    assert install.index("configure/00_networks.yml") < install.index("Write the egress proxy configuration")
    uninstall = (ROLE / "tasks/state/uninstall.yml").read_text()
    assert 'egress_proxy_networks_action: "forget"' in uninstall
    assert "egress_proxy_all_networks | length == 0" in uninstall


def listeners_service() -> str:
    env = Environment(undefined=StrictUndefined)
    return env.from_string((ROLE / "templates/egress-proxy-listeners.service.j2").read_text()).render(
        ansible_managed="managed",
        egress_proxy_all_networks=NETWORKS,
        egress_proxy_service="squid",
    )


@pytest.mark.parametrize("up_after", [0, 2, 1000])
def test_boot_service_restarts_squid_once_the_bridges_are_up(tmp_path, up_after) -> None:
    """The service's own command, with stand-ins: the second network's address appears after a few looks, or never."""
    (command,) = re.findall(r"^ExecStart=/bin/sh -c '(.*)'$", listeners_service(), re.M)
    log = tmp_path / "log"
    for name, body in {
        "ip": f'echo "$*" >> {log}; [ "$6" = {NETWORKS[0]["listen_address"]}/32 ] && echo up && exit 0; '
        f'[ "$(grep -c {NETWORKS[1]["listen_address"]} {log})" -gt {up_after} ] && echo up; exit 0',
        "sleep": f'echo "sleep $1" >> {log}',
        "systemctl": f'echo "systemctl $*" >> {log}',
    }.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin"}
    subprocess.run(["/bin/sh", "-c", command], env=env, check=True, timeout=60)
    lines = log.read_text().splitlines()
    assert lines[-1] == "systemctl restart squid.service"
    assert lines.count("sleep 2") == min(up_after, 59)


def test_boot_service_covers_every_network_and_leaves_with_the_proxy() -> None:
    install = (ROLE / "tasks/state/install.yml").read_text()
    uninstall = (ROLE / "tasks/state/uninstall.yml").read_text()
    assert "configure/02_listeners.yml" in install and "configure/02_listeners.yml" in uninstall
    assert "{{ egress_proxy_listeners_unit }}" in uninstall
