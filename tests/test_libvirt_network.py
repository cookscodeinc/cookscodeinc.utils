# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check the temporary network and guest interface contract."""

import ipaddress
import json
import re
import runpy
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment, StrictUndefined

ROLES = Path(__file__).resolve().parents[1] / "roles"
NETWORK = ROLES / "libvirt_network"
GUEST = ROLES / "libvirt_guest"


def ansible_like(env: Environment) -> Environment:
    """Add the Ansible test and filter the guard comparison uses."""
    env.tests["search"] = lambda value, pattern: re.search(pattern, value) is not None
    env.filters["regex_escape"] = re.escape
    return env


def test_network_creation_is_opt_in() -> None:
    defaults = yaml.safe_load((NETWORK / "defaults/main.yml").read_text())
    assert defaults["libvirt_network_create_approved"] is False
    assert defaults["libvirt_network_reuse_guard_approved"] is False
    assert defaults["libvirt_network_guard_scope"] == "legacy"
    main = yaml.safe_load((NETWORK / "tasks/main.yml").read_text())
    assert main[1]["when"] == [
        "libvirt_network_create_approved | bool",
        "not ansible_check_mode",
        'libvirt_network_state == "present"',
    ]


def test_temporary_network_and_guard_order() -> None:
    tasks = yaml.safe_load((NETWORK / "tasks/state/install.yml").read_text())[1]
    actions = [
        a["ansible.builtin.command"]["argv"]
        for a in tasks["block"]
        if "ansible.builtin.command" in a
    ]
    assert actions[0][:2] == ["nft", "--check"]
    assert actions[1][:2] == ["nft", "--file"]
    assert actions[2][3] == "net-create"
    assert not any("net-define" in argv or "net-autostart" in argv for argv in actions)


def test_network_templates_do_not_enable_egress() -> None:
    env = Environment(undefined=StrictUndefined, autoescape=False)
    values = {
        "libvirt_network_name": "vm-fixture",
        "libvirt_network_bridge": "virbr-vm",
        "libvirt_network_guard_table": "cookscodeinc_guard",
        "libvirt_network_addresses": {
            "host": "192.168.100.1",
            "guest": "192.168.100.2",
            "prefix": 28,
        },
    }
    xml = ET.fromstring(
        env.from_string((NETWORK / "templates/network.xml.j2").read_text()).render(
            values
        )
    )
    assert xml.find("forward") is None
    assert xml.find("ip/dhcp") is None
    dns = xml.find("dns")
    assert dns is not None and dns.get("enable") == "no"
    guard = env.from_string((NETWORK / "templates/guard.nft.j2").read_text()).render(
        values
    )
    assert "flush" not in guard
    assert 'forward iifname "virbr-vm" drop' in guard
    assert 'forward oifname "virbr-vm" drop' in guard
    assert 'input iifname "virbr-vm" drop' in guard
    assert 'output oifname "virbr-vm" drop' in guard
    assert "tcp sport 22 ct state established ct direction reply accept" in guard
    assert (
        "tcp dport 22 ct state { new, established } ct direction original accept"
        in guard
    )


def test_guest_static_network_has_no_routes_or_dns() -> None:
    env = Environment(undefined=StrictUndefined, autoescape=False)
    config = yaml.safe_load(
        env.from_string((GUEST / "templates/network-config.yml.j2").read_text()).render(
            libvirt_network_verified={
                "mac": "52:54:00:00:00:02",
                "addresses": {"guest": "192.168.100.2", "prefix": 28},
            }
        )
    )
    interface = config["ethernets"]["fixture"]
    assert interface["dhcp4"] is False
    assert interface["dhcp6"] is False
    assert interface["accept-ra"] is False
    assert interface["link-local"] == []
    assert interface["addresses"] == ["192.168.100.2/28"]
    assert not {"routes", "gateway4", "nameservers"} & interface.keys()


@pytest.mark.parametrize(
    ("version", "output", "expected"),
    [
        ("24.04", "ubuntu-lts-latest, ubuntu24.04, ubuntunoble\n", True),
        ("24.04", "ubuntu24.04\n", True),
        ("24.04", "ubuntu24.04-extra, ubuntu24.040", False),
        ("24.04", "ubuntu22.04", False),
        ("22.04", "ubuntu22.04, ubuntujammy", True),
        ("22.04", "ubuntu22.040", False),
    ],
)
def test_actual_os_alias_condition(version: str, output: str, expected: bool) -> None:
    tasks = yaml.safe_load((GUEST / "tasks/preflight/02_inputs.yml").read_text())
    task = next(
        a
        for a in tasks
        if a["name"]
        == "Require the reviewed cloud initialization and operating system options"
    )
    expr = task["ansible.builtin.assert"]["that"][1]
    env = Environment(undefined=StrictUndefined, autoescape=False)
    assert (
        env.compile_expression(expr)(
            libvirt_guest_osinfo={"stdout": output},
            libvirt_guest_ubuntu_version=version,
            libvirt_guest_network_from_caller=False,
        )
        is expected
    )


@pytest.mark.parametrize(
    ("scenario", "expected"),
    [
        ("clear", True),
        ("route", False),
        ("address", False),
        ("bridge", False),
        ("reserved-network", False),
        ("reserved-bridge", False),
        ("reserved-subnet", False),
        ("guest-network", False),
        ("guest-mac", False),
        ("guard", False),
        ("bridge-scope-existing-legacy", True),
        ("bridge-scope-collision", False),
        ("reuse", True),
        ("reuse-missing", False),
        ("reuse-family", False),
        ("reuse-bridge", False),
        ("reuse-inactive", False),
        ("reuse-inactive-mac", False),
        ("public", False),
    ],
)
def test_actual_collision_preflight(
    scenario: str, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Execute the actual read-only preflight against synthetic command output."""
    tasks = yaml.safe_load((NETWORK / "tasks/preflight/02_inputs.yml").read_text())
    source = tasks[1]["ansible.builtin.command"]["argv"][2]
    subnet = "8.8.8.0/28" if scenario == "public" else "192.168.100.0/28"

    name = "vm-sandbox" if scenario == "reserved-network" else "default"
    bridge = "virbr-vm" if scenario == "reserved-bridge" else "virbr0"
    ip = "192.168.100.1" if scenario == "reserved-subnet" else "192.168.122.1"
    network = "vm-sandbox" if scenario == "guest-network" else "default"
    mac = "52:54:00:00:00:02" if scenario == "guest-mac" else "52:54:00:00:00:01"
    virsh = ("virsh", "-c", "qemu:///system")
    responses = {
        ("ip", "-j", "link", "show"): json.dumps(
            [{"ifname": "virbr-vm"}]
            if scenario in ("bridge", "reuse-bridge")
            else []
        ),
        ("ip", "-j", "-4", "route", "show", "table", "all"): json.dumps(
            [{"dst": "192.168.0.0/16"}] if scenario == "route" else []
        ),
        ("ip", "-j", "-4", "address", "show"): json.dumps(
            [
                {
                    "ifname": "eth0",
                    "addr_info": [
                        {"family": "inet", "local": "192.168.100.1", "prefixlen": 24}
                    ],
                }
            ]
            if scenario == "address"
            else []
        ),
        (*virsh, "net-list", "--all", "--name"): name + "\n",
        (*virsh, "net-dumpxml", name): (
            f'<network><name>{name}</name><bridge name="{bridge}"/>'
            f'<ip address="{ip}" prefix="24"/></network>'
        ),
        (*virsh, "list", "--all", "--name"): (
            "fixture\n" if scenario.startswith("guest-") else ""
        ),
        (*virsh, "list", "--all", "--persistent", "--name"): (
            "fixture\n" if scenario.startswith("reuse-inactive") else ""
        ),
        (*virsh, "dumpxml", "fixture", "--inactive"): (
            '<domain><devices><interface><source network="'
            + ("vm-sandbox" if scenario == "reuse-inactive" else "default")
            + '"/><mac address="'
            + (
                "52:54:00:00:00:02"
                if scenario == "reuse-inactive-mac"
                else "52:54:00:00:00:01"
            )
            + '"/></interface></devices></domain>'
        ),
        (*virsh, "dumpxml", "fixture"): (
            f'<domain><devices><interface><source network="{network}"/>'
            f'<mac address="{mac}"/></interface></devices></domain>'
        ),
        ("nft", "-j", "list", "tables"): json.dumps(
            {
                "nftables": (
                    [
                        {
                            "table": {
                                "name": (
                                    "cookscodeinc_guard_virbr_vm"
                                    if scenario == "bridge-scope-collision"
                                    else "cookscodeinc_guard"
                                ),
                                "family": (
                                    "ip" if scenario == "reuse-family" else "inet"
                                ),
                            }
                        }
                    ]
                    if scenario
                    in (
                        "guard",
                        "bridge-scope-existing-legacy",
                        "bridge-scope-collision",
                        "reuse",
                        "reuse-family",
                        "reuse-bridge",
                        "reuse-inactive",
                        "reuse-inactive-mac",
                    )
                    else []
                )
            }
        ),
    }

    def fixture(args: tuple[str, ...], **kwargs: object) -> str:
        assert kwargs.get("text") is True
        return responses[args]

    monkeypatch.setattr(subprocess, "check_output", fixture)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "fixture",
            "vm-sandbox",
            "virbr-vm",
            subnet,
            "52:54:00:00:00:02",
            (
                "cookscodeinc_guard_virbr_vm"
                if scenario.startswith("bridge-scope")
                else "cookscodeinc_guard"
            ),
            "true" if scenario.startswith("reuse") else "false",
        ],
    )
    if expected:
        exec(compile(source, "network-fixture", "exec"), {})
    else:
        with pytest.raises(SystemExit):
            exec(compile(source, "network-fixture", "exec"), {})


def test_reuse_never_writes_guard_and_rechecks_before_guest() -> None:
    tasks = yaml.safe_load((NETWORK / "tasks/state/install.yml").read_text())[1][
        "block"
    ]
    writes = [
        t
        for t in tasks
        if t["name"]
        in (
            "Render scoped firewall guard",
            "Validate firewall transaction",
            "Install only the new interface-scoped firewall table",
        )
    ]
    assert len(writes) == 3
    assert all(t["when"] == "not libvirt_network_reuse_guard_approved" for t in writes)
    names = [t["name"] for t in tasks]
    assert names.index(
        "Reverify retained guard immediately before network creation"
    ) < names.index("Create temporary Libvirt network")
    assert names.index("Reverify retained guard after network creation") > names.index(
        "Create temporary Libvirt network"
    )
    guard_tasks = yaml.safe_load(
        (NETWORK / "tasks/configure/01_verify_guard.yml").read_text()
    )
    assert guard_tasks[0]["ansible.builtin.command"]["argv"] == [
        "nft",
        "list",
        "table",
        "inet",
        "{{ libvirt_network_guard_table }}",
    ]
    assert guard_tasks[0]["changed_when"] is False
    assert len(guard_tasks) == 2


def test_guard_listing_and_creation_policy_match() -> None:
    env = Environment(undefined=StrictUndefined, autoescape=False)
    values = {
        "libvirt_network_guard_table": "cookscodeinc_guard",
        "libvirt_network_bridge": "virbr-vm",
        "libvirt_network_addresses": {
            "guest": "192.168.100.2",
            "host": "192.168.100.1",
        },
    }
    creation = env.from_string((NETWORK / "templates/guard.nft.j2").read_text()).render(
        values
    )
    listing = env.from_string(
        (NETWORK / "templates/guard-list.nft.j2").read_text()
    ).render(values)
    prefix = "add rule inet cookscodeinc_guard "
    expected: dict[str, list[str]] = {}
    for line in creation.splitlines():
        if line.startswith(prefix):
            chain, rule = line[len(prefix) :].split(" ", 1)
            expected.setdefault(chain, []).append(
                rule.replace("{ new, established }", "{ established, new }")
            )
    actual: dict[str, list[str]] = {}
    chain = ""
    for raw_line in listing.splitlines():
        line = raw_line.strip()
        if line.startswith("chain "):
            chain = line.split()[1]
        elif line.startswith(("iifname ", "oifname ")):
            actual.setdefault(chain, []).append(line)
    assert actual == expected
    assert listing.count("type filter hook") == 3
    assert listing.count("priority filter - 5; policy accept;") == 3
    assert listing.count("chain ") == 3


@pytest.mark.parametrize(
    "change",
    ["none", "whitespace", "extra", "drop", "priority", "state", "address", "order"],
)
def test_actual_guard_listing_comparison(change: str) -> None:
    # Execute the same assertion expression in Jinja, with Ansible's equalto test.
    env = Environment(undefined=StrictUndefined, autoescape=False)
    values = {
        "libvirt_network_guard_table": "cookscodeinc_guard",
        "libvirt_network_bridge": "virbr-vm",
        "libvirt_network_addresses": {
            "guest": "192.168.100.2",
            "host": "192.168.100.1",
        },
    }
    expected = env.from_string(
        (NETWORK / "templates/guard-list.nft.j2").read_text()
    ).render(values)
    actual = expected
    if change == "whitespace":
        actual = (
            "\n"
            + "\n".join("   " + line.strip() for line in expected.splitlines())
            + "\n"
        )
    elif change == "extra":
        actual = actual.replace("chain forward {", "chain extra { }\nchain forward {")
    elif change == "drop":
        actual = actual.replace(
            'iifname "virbr-vm" drop', 'iifname "virbr-vm" accept', 1
        )
    elif change == "priority":
        actual = actual.replace("priority filter - 5", "priority filter + 5", 1)
    elif change == "state":
        actual = actual.replace("ct direction reply", "ct direction original")
    elif change == "address":
        actual = actual.replace("192.168.100.2", "192.168.100.3", 1)
    elif change == "order":
        lines = actual.splitlines()
        lines[3], lines[4] = lines[4], lines[3]
        actual = "\n".join(lines)
    task = yaml.safe_load(
        (NETWORK / "tasks/configure/01_verify_guard.yml").read_text()
    )[1]
    expr = task["ansible.builtin.assert"]["that"][0]
    ansible_like(env)
    assert env.compile_expression(expr)(
        libvirt_network_existing_guard={"stdout_lines": actual.splitlines()},
        lookup=lambda *_: expected,
    ) is (change in ("none", "whitespace"))


@pytest.mark.parametrize(
    ("scope", "bridge", "expected"),
    [
        ("legacy", "virbr-vm", "cookscodeinc_guard"),
        ("bridge", "virbr-kube", "cookscodeinc_guard_virbr_kube"),
        ("bridge", "virbr-vm", "cookscodeinc_guard_virbr_vm"),
    ],
)
def test_guard_scope_identity(scope: str, bridge: str, expected: str) -> None:
    values = yaml.safe_load((NETWORK / "vars/main.yml").read_text())
    env = Environment(undefined=StrictUndefined, autoescape=False)
    base = env.from_string(values["libvirt_network_guard_base"]).render(libvirt_network_guard_label="")
    result = (
        env.from_string(values["libvirt_network_guard_table"])
        .render(
            libvirt_network_guard_base=base,
            libvirt_network_guard_scope=scope,
            libvirt_network_bridge=bridge,
        )
        .strip()
    )
    assert result == expected
    creation = env.from_string((NETWORK / "templates/guard.nft.j2").read_text()).render(
        libvirt_network_guard_table=result,
        libvirt_network_bridge=bridge,
        libvirt_network_addresses={"guest": "192.168.100.18", "host": "192.168.100.17"},
    )
    assert creation.splitlines()[0] == f"create table inet {expected}"
    assert "flush" not in creation
    assert f'forward iifname "{bridge}" drop' in creation
    assert f'forward oifname "{bridge}" drop' in creation


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        (None, True),
        ("cookscodeinc_guard", True),
        ("cookscodeinc_guard_virbr_kube", True),
        ("cookscodeinc_guard_virbr_vm", False),
        ("unrelated", False),
        ("cookscodeinc_guard; flush ruleset", False),
    ],
)
def test_guest_checks_exact_guard_identity(table: str | None, expected: bool) -> None:
    tasks = yaml.safe_load((GUEST / "tasks/preflight/02_inputs.yml").read_text())
    index = next(
        i
        for i, t in enumerate(tasks)
        if t["name"] == "Require the legacy or exact bridge-specific guard identity"
    )
    task = tasks[index]
    env = Environment(undefined=StrictUndefined, autoescape=False)
    env.tests["match"] = lambda value, pattern: re.match(pattern, value) is not None
    evidence = {"bridge": "virbr-kube"}
    if table is not None:
        evidence["guard_table"] = table
    result = env.compile_expression(task["ansible.builtin.assert"]["that"][1])(
        libvirt_network_verified=evidence
    )
    assert result is expected
    assert tasks[index + 1]["ansible.builtin.command"]["argv"][-1] == (
        "{{ libvirt_network_verified.guard_table | default('cookscodeinc_guard') }}"
    )


def test_scoped_guard_verified_before_evidence() -> None:
    tasks = yaml.safe_load((NETWORK / "tasks/state/install.yml").read_text())[1][
        "block"
    ]
    index = next(
        i
        for i, t in enumerate(tasks)
        if t["name"] == "Verify the exact new bridge-specific guard after creation"
    )
    assert tasks[index]["when"] == [
        'libvirt_network_guard_scope == "bridge"',
        "not libvirt_network_reuse_guard_approved",
    ]
    evidence = next(
        i
        for i, t in enumerate(tasks)
        if t["name"] == "Expose same-run fixture network evidence"
    )
    assert index < evidence
    assert tasks[evidence]["ansible.builtin.set_fact"]["libvirt_network_verified"][
        "guard_table"
    ] == ("{{ libvirt_network_guard_table }}")


GUARD_VALUES = {
    "libvirt_network_guard_table": "cookscodeinc_guard_virbr_forgejoci",
    "libvirt_network_bridge": "virbr-forgejoci",
    "libvirt_network_addresses": {"guest": "192.168.100.66", "host": "192.168.100.65"},
}
RELAY = (
    'iifname "virbr-forgejoci" ip saddr 192.168.100.66 ip daddr 192.168.100.65 '
    'tcp dport 13300 ct state { established, new } ct direction original accept '
    'comment "forgejo-ci-relay-request"'
)


@pytest.mark.parametrize(
    ("extras", "approved", "expected"),
    [
        ([], [], True),
        ([RELAY], ["forgejo-ci-relay-request"], True),
        ([RELAY], [], False),
        ([RELAY.replace("accept", "drop")], ["other-tag"], False),
    ],
)
def test_guard_comparison_allows_only_approved_tagged_rules(
    extras: list[str], approved: list[str], expected: bool
) -> None:
    env = ansible_like(Environment(undefined=StrictUndefined, autoescape=False))
    base = env.from_string((NETWORK / "templates/guard-list.nft.j2").read_text()).render(
        GUARD_VALUES
    )
    lines = base.splitlines()
    actual = lines[:3] + extras + lines[3:]
    task = yaml.safe_load((NETWORK / "tasks/configure/01_verify_guard.yml").read_text())[1]
    expr = task["ansible.builtin.assert"]["that"][0]
    result = env.compile_expression(expr)(
        libvirt_network_existing_guard={"stdout_lines": actual},
        libvirt_network_guard_extra_comments=approved,
        lookup=lambda *_: base,
    )
    assert result is expected


PROBE = runpy.run_path(str(NETWORK / "files/lifecycle_probe.py"))


def fake_virsh(monkeypatch: pytest.MonkeyPatch, lists: dict[tuple[str, ...], str]) -> None:
    def virsh(*args: str) -> str:
        if args[0] == "net-dumpxml":
            return (
                "<network><name>vm-ci</name><uuid>u</uuid>"
                '<bridge name="virbr-ci" stp="off" delay="0"/><dns enable="no"/>'
                '<ip address="192.168.100.65" prefix="28"/></network>'
            )
        return lists.get(args, "")

    monkeypatch.setitem(PROBE["verify_network_inventory"].__globals__, "virsh", virsh)


@pytest.mark.parametrize(
    "case",
    [
        # active, persistent, mode, expected (present, defined) or None for refusal
        ("vm-ci", "", "transient", (True, False)),
        ("vm-ci", "vm-ci", "transient", None),
        ("vm-ci", "vm-ci", "persistent", (True, True)),
        ("", "vm-ci", "persistent", (False, True)),
        ("vm-ci", "", "persistent", (True, False)),
    ],
)
def test_probe_network_modes(
    monkeypatch: pytest.MonkeyPatch, case: tuple[str, str, str, tuple[bool, bool] | None]
) -> None:
    active, persistent, mode, expected = case
    names = "\n".join(sorted({active, persistent} - {""}))
    fake_virsh(
        monkeypatch,
        {
            ("net-list", "--name"): active,
            ("net-list", "--all", "--name"): names,
            ("net-list", "--all", "--persistent", "--name"): persistent,
        },
    )
    arguments = (
        ("vm-ci", "virbr-ci", "u"),
        ipaddress.IPv4Network("192.168.100.64/28"),
        "192.168.100.65",
        mode,
    )
    if expected is None:
        with pytest.raises(ValueError):
            PROBE["verify_network_inventory"](*arguments)
    else:
        assert PROBE["verify_network_inventory"](*arguments) == expected


def test_persistence_files_keep_guard_first() -> None:
    env = Environment(undefined=StrictUndefined, autoescape=False)
    values = {"libvirt_network_guard_dir": "/etc/cookscodeinc-guards", "libvirt_network_guard_label": "", "libvirt_network_guards": "cookscodeinc-guards"}
    loader = env.from_string((NETWORK / "templates/guard-loader.service.j2").read_text()).render(values)
    order = env.from_string((NETWORK / "templates/libvirt-guard-order.conf.j2").read_text()).render(values)
    hook = env.from_string((NETWORK / "templates/network-hook.py.j2").read_text()).render(values)
    assert "Before=libvirtd.service" in loader and "WantedBy=sysinit.target" in loader
    assert "After=cookscodeinc-guards.service" in order
    assert '("start", "begin")' in hook and "refusing to start" in hook
    assert "disable_ipv6=1" in hook
    compile(hook, "hook", "exec")
    persist = yaml.safe_load((NETWORK / "tasks/state/persist.yml").read_text())
    names = [task["name"] for task in persist]
    assert names.index("Save the exact live guard as an atomic replace-on-load file") < names.index(
        "Autostart the network with libvirt"
    )
    assert any("libvirt_network_guest_autostart" in str(task.get("when", "")) for task in persist)


def test_every_lifecycle_state_passes_argument_validation() -> None:
    """Each state lifecycle.yml handles must be an allowed argument choice."""
    spec = yaml.safe_load((NETWORK / "meta/argument_specs.yml").read_text())
    choices = set(spec["argument_specs"]["main"]["options"]["libvirt_network_state"]["choices"])
    lifecycle = (NETWORK / "tasks/state/lifecycle.yml").read_text()
    handled = set(re.findall(r'"(\w+)": "\w+"', lifecycle.split("_approved")[0]))
    assert {"started", "stopped", "recover", "persist"} <= handled
    assert handled | {"present", "inspect", "teardown"} == choices
