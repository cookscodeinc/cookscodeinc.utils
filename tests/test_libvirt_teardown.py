# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A VM removed completely: libvirt_guest and libvirt_network, state teardown (decided: "teardowns for each vm
that actually remove them completely").

The real roles run under real Ansible against the stand-in host of libvirt_standins.py, which has a second VM that must
never change. Refusals that need no Ansible run the two real probes directly.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from libvirt_standins import (
    BRIDGE,
    HOST_UUID,
    NAME,
    NETWORK_UUID,
    OTHER,
    OTHER_BRIDGE,
    OTHER_NETWORK_UUID,
    OTHER_TABLE,
    OTHER_UUID,
    ROOT,
    SUBNET,
    TABLE,
    UUID,
    Host,
    guard_text,
)

GUEST = {
    "libvirt_guest_state": "teardown",
    "libvirt_guest_teardown_approved": True,
    "libvirt_guest_name": NAME,
    "libvirt_guest_network": NAME,
    "libvirt_guest_expected_uuid": UUID,
    "libvirt_guest_expected_host_uuid": HOST_UUID,
    "libvirt_guest_expected_network_uuid": NETWORK_UUID,
    "libvirt_guest_shutdown_timeout": 15,
}
NETWORK = {
    "libvirt_network_state": "teardown",
    "libvirt_network_teardown_approved": True,
    "libvirt_network_name": NAME,
    "libvirt_network_bridge": BRIDGE,
    "libvirt_network_subnet": SUBNET,
    "libvirt_network_guard_scope": "bridge",
    "libvirt_network_expected_uuid": NETWORK_UUID,
    "libvirt_network_expected_host_uuid": HOST_UUID,
    # A site's settings list the tagged rules of its proxy; the teardown must not accept them because of that.
    "libvirt_network_guard_extra_comments": ["egress-proxy-example-request"],
}
SAVED_BY_PERSIST = (
    "Create the persistent guard directory",
    "Save the exact live guard as an atomic replace-on-load file",
    "Read the networks this host protects",
    "Record this network, its bridge and its guard",
)
PROXY_RULE = (
    f'        iifname "{BRIDGE}" ip saddr 192.0.2.34 ip daddr 192.0.2.33 tcp dport 3128 '
    'ct state { established, new } accept comment "egress-proxy-example-request"\n'
)


@pytest.fixture(scope="module")
def saved(tmp_path_factory) -> tuple[dict[str, bytes], bytes]:
    """What the role's real persist tasks save for both networks, and networks.json as it is with agent-other alone."""
    host = Host(tmp_path_factory.mktemp("persist"))
    tasks = yaml.safe_load((ROOT / "roles/libvirt_network/tasks/state/persist.yml").read_text())
    real = [task for task in tasks if task["name"] in SAVED_BY_PERSIST]
    assert [task["name"] for task in real] == list(SAVED_BY_PERSIST)
    plays = [
        {
            "hosts": "localhost",
            "gather_facts": False,
            "vars": {
                "libvirt_network_name": name,
                "libvirt_network_bridge": bridge,
                "libvirt_network_guard_table": table,
                "libvirt_network_existing_guard": {"stdout": host.get()["tables"][table]["text"]},
            },
            "tasks": [
                *real,
                {"ansible.builtin.command": f"cp {host.guards}/networks.json {host.dir}/record-{name}.json"},
            ],
        }
        for name, bridge, table in ((OTHER, OTHER_BRIDGE, OTHER_TABLE), (NAME, BRIDGE, TABLE))
    ]
    done = host.ansible(plays)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-1000:]
    files = {path.name: path.read_bytes() for path in host.guards.iterdir()}
    assert set(files) == {"networks.json", f"{TABLE}.nft", f"{OTHER_TABLE}.nft"}
    return files, (host.dir / f"record-{OTHER}.json").read_bytes()


@pytest.fixture
def make_host(tmp_path, saved):
    def make(**options) -> Host:
        host = Host(tmp_path, **options)
        for name, content in saved[0].items():
            (host.guards / name).write_bytes(content)
        for name in (NAME, OTHER):
            (host.guards / f"{name}.xml").write_text(host.get()["networks"][name]["xml"] + "\n")
        return host

    return make


@pytest.fixture
def host(make_host) -> Host:
    return make_host()


def teardown(host: Host, *roles: str, options: tuple = (), hold: bool = True, **settings) -> tuple[int, str, int]:
    """Call the given roles as a VM role does; return the exit code, the output and how many tasks changed something."""
    values = {"libvirt_guest": GUEST, "libvirt_network": NETWORK}
    tasks = [
        {
            "ansible.builtin.include_role": {"name": f"cookscodeinc.utils.{role}"},
            "vars": {**values[role], **{key: value for key, value in settings.items() if key.startswith(role)}},
        }
        for role in roles
    ]
    done = host.ansible([{"hosts": "localhost", "gather_facts": False, "tasks": tasks}], *options, hold=hold)
    changed = re.search(r"localhost\s*:\s*ok=\d+\s+changed=(\d+)", done.stdout)
    output = " ".join((done.stdout + done.stderr).split())
    return done.returncode, output, int(changed.group(1)) if changed else -1


def refused(host: Host, role: str, **values) -> str:
    """Run the role's probe with a request it must refuse, with nothing changed; return its reason."""
    program = "connected_teardown_probe.py" if role == "libvirt_guest" else "teardown_probe.py"
    want = {
        "uri": "qemu:///system",
        "name": NAME,
        "uuid": UUID if role == "libvirt_guest" else NETWORK_UUID,
        "host_uuid": HOST_UUID,
        "network": NAME,
        "network_uuid": NETWORK_UUID,
        "directory": str(host.folder),
        "bridge": BRIDGE,
        "subnet": SUBNET,
        "table": TABLE,
        "guard_dir": str(host.guards),
        **values,
    }
    before = host.snapshot()
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(ROOT / "roles" / role / "files" / program), json.dumps(want)],
        env={**os.environ, "PATH": f"{host.programs}:{os.environ['PATH']}", "FAKE_HOST": str(host.state)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1 and "Traceback" not in done.stderr, done.stdout + done.stderr
    assert host.snapshot() == before and not host.get()["changes"]
    return done.stderr


@pytest.mark.parametrize("nested", [False, True], ids=["ordinary", "nested"])
def test_a_vm_is_removed_completely_and_the_second_run_changes_nothing(make_host, saved, nested) -> None:
    host = make_host(nested=nested)
    state, files = host.snapshot()
    rc, output, _ = teardown(host, "libvirt_guest", "libvirt_network")
    assert rc == 0, output[-3000:]
    assert host.get()["changes"] == [
        f"shutdown {NAME}",
        f"pool-destroy {NAME}",
        f"pool-undefine {NAME}",
        f"undefine {NAME}",
        f"net-destroy {NAME}",
        f"net-undefine {NAME}",
        f"nft-delete {TABLE}",
    ]
    left_state, left_files = host.snapshot()
    for kind, own in (("guests", NAME), ("networks", NAME), ("pools", NAME), ("tables", TABLE)):
        assert left_state[kind] == {name: item for name, item in state[kind].items() if name != own}, kind
    expected = {
        path: content
        for path, content in files.items()
        if not path.startswith(f"images/{NAME}") and path not in (f"guards/{NAME}.xml", f"guards/{TABLE}.nft")
    }
    # Byte for byte what persist writes with only the other network, so its next run reports no change.
    expected["guards/networks.json"] = saved[1]
    assert left_files == expected

    host.set(changes=[])
    rc, output, changed = teardown(host, "libvirt_guest", "libvirt_network")
    assert (rc, changed) == (0, 0), output[-3000:]
    assert host.get()["changes"] == [] and host.snapshot() == (left_state, left_files)


def test_check_mode_says_what_goes_and_changes_nothing(host) -> None:
    # The proxy still has its rule: a real run takes it away before these two calls.
    text = guard_text(TABLE, BRIDGE, "192.0.2.33", "192.0.2.34").replace(
        "policy accept;\n", "policy accept;\n" + PROXY_RULE, 1
    )
    host.edit("tables", TABLE, text=text)
    before = host.snapshot()
    rc, output, changed = teardown(host, "libvirt_guest", "libvirt_network", options=("--check",), hold=False)
    assert (rc, changed) == (0, 0), output[-3000:]
    assert str(host.folder / "disk.qcow2") in output and f"{TABLE}.nft" in output
    assert host.snapshot() == before and host.get()["changes"] == []


@pytest.mark.parametrize(
    ("settings", "shown"),
    [
        ({"libvirt_guest_expected_uuid": OTHER_UUID}, f"{NAME} is another guest ({UUID}), not {OTHER_UUID}"),
        ({"libvirt_guest_teardown_approved": False}, "needs libvirt_guest_teardown_approved: true"),
        ({"libvirt_guest_expected_network_uuid": ""}, "libvirt_guest_expected_network_uuid"),
    ],
    ids=["another-uuid", "not-approved", "no-network-uuid"],
)
def test_another_guest_or_no_approval_is_refused(host, settings, shown) -> None:
    before = host.snapshot()
    rc, output, _ = teardown(host, "libvirt_guest", **settings)
    assert rc != 0 and shown in output, output[-3000:]
    assert host.snapshot() == before and host.get()["changes"] == []


@pytest.mark.parametrize("role", ["libvirt_guest", "libvirt_network"])
def test_nothing_is_removed_without_the_hosts_lifecycle_lock(host, role) -> None:
    if role == "libvirt_network":
        remove_guest_by_hand(host)
    before = host.snapshot()
    rc, output, _ = teardown(host, role, hold=False)
    assert rc != 0 and "Exclusive host lifecycle lock is not held" in output, output[-3000:]
    assert host.snapshot() == before and host.get()["changes"] == []


def test_an_unexpected_file_stops_before_the_guest_is_touched_and_is_listed(host) -> None:
    (host.folder / "data.qcow2").write_text("a second disk")
    (host.folder / "notes").mkdir()
    before = host.snapshot()
    rc, output, _ = teardown(host, "libvirt_guest")
    assert rc != 0 and f"{host.folder} also holds data.qcow2, notes" in output, output[-3000:]
    assert host.snapshot() == before and host.get()["changes"] == []


def test_a_guest_that_does_not_shut_down_is_never_forced_and_nothing_is_removed(host) -> None:
    host.edit("guests", NAME, obeys=False)
    before = host.snapshot()
    rc, output, _ = teardown(host, "libvirt_guest")
    assert rc != 0 and "It was not forced and nothing was removed" in output, output[-3000:]
    assert host.snapshot() == before and host.get()["changes"] == [f"shutdown {NAME}"]


@pytest.mark.parametrize("stopped_at", ["undefine", "nft-delete"])
def test_an_interrupted_teardown_is_finished_by_the_next_run(host, stopped_at) -> None:
    host.set(fail=stopped_at)
    rc, output, _ = teardown(host, "libvirt_guest", "libvirt_network")
    assert rc != 0 and f"{stopped_at} " in " ".join(host.get()["changes"]), output[-3000:]
    assert not host.folder.exists(), "the disk goes first, so its space is free whatever stops later"
    rc, output, _ = teardown(host, "libvirt_guest", "libvirt_network")
    assert rc == 0, output[-3000:]
    state, files = host.snapshot()
    assert not {NAME} & {*state["guests"], *state["networks"], *state["pools"]} and TABLE not in state["tables"]
    assert not [path for path in files if NAME in path or TABLE in path]


def remove_guest_by_hand(host: Host) -> None:
    host.set(guests={OTHER: host.get()["guests"][OTHER]})


@pytest.mark.parametrize("state", ["running", "shut off"])
def test_a_network_with_a_guest_on_it_is_refused(host, state) -> None:
    host.edit("guests", NAME, state=state)
    before = host.snapshot()
    rc, output, _ = teardown(host, "libvirt_network")
    assert rc != 0 and f"Guests defined on it: {NAME}." in output, output[-3000:]
    assert host.snapshot() == before and host.get()["changes"] == []


@pytest.mark.parametrize(
    ("rule", "shown"),
    [
        (PROXY_RULE, "Rules of a proxy or relay in its guard: egress-proxy-example-request."),
        (re.sub(" comment .*", "", PROXY_RULE), "Existing guard differs from the reviewed policy"),
    ],
    ids=["tagged-rule-of-a-proxy", "unknown-rule"],
)
def test_a_guard_with_other_rules_is_refused(host, rule, shown) -> None:
    remove_guest_by_hand(host)
    text = host.get()["tables"][TABLE]["text"]
    host.edit("tables", TABLE, text=text.replace("policy accept;\n", "policy accept;\n" + rule, 1))
    before = host.snapshot()
    rc, output, _ = teardown(host, "libvirt_network")
    assert rc != 0 and shown in output, output[-3000:]
    assert host.snapshot() == before and host.get()["changes"] == []


def test_a_network_that_was_never_saved_is_removed_too(host) -> None:
    remove_guest_by_hand(host)
    host.edit("networks", NAME, persistent=False)
    shutil.rmtree(host.guards)
    rc, output, _ = teardown(host, "libvirt_network")
    assert rc == 0, output[-3000:]
    assert host.get()["changes"] == [f"net-destroy {NAME}", f"nft-delete {TABLE}"]
    assert not host.guards.exists()


def test_the_last_network_leaves_a_record_the_hook_and_the_loader_accept(host) -> None:
    """The hook and the loader stay installed: with no network left they must do nothing, not fail a boot."""
    remove_guest_by_hand(host)
    for path in (host.guards / f"{OTHER}.xml", host.guards / f"{OTHER_TABLE}.nft"):
        path.unlink()
    record = host.guards / "networks.json"
    record.write_text(json.dumps({NAME: {"bridge": BRIDGE, "table": TABLE}}))
    rc, output, _ = teardown(host, "libvirt_network")
    assert rc == 0, output[-3000:]
    assert [path.name for path in host.guards.iterdir()] == ["networks.json"] and json.loads(record.read_text()) == {}

    def rendered(template: str) -> str:
        text = (ROOT / "roles/libvirt_network/templates" / template).read_text()
        return text.replace("{{ libvirt_network_guard_dir }}", str(host.guards))

    hook = [sys.executable, "-I", "-c", rendered("network-hook.py.j2"), "default", "start", "begin"]
    assert subprocess.run(hook, check=False).returncode == 0
    command = re.search(r"^ExecStart=(.*)$", rendered("guard-loader.service.j2"), re.M)
    assert command and subprocess.run(["/bin/sh", "-c", command.group(1)], check=False).returncode == 0


def test_the_networkless_lab_guest_keeps_its_own_teardown(host) -> None:
    before = host.snapshot()
    rc, output, _ = teardown(host, "libvirt_guest", libvirt_guest_network="")
    assert rc != 0 and "Inspect the stopped disposable fixture" in output and "Lifecycle stopped" in output
    assert host.snapshot() == before and host.get()["changes"] == []


# What each probe refuses besides the cases above. "guest" and "network" edit the stand-in host's agent-example.
def test_the_guest_probe_refuses_what_it_does_not_know(host) -> None:
    assert f"this is the host {HOST_UUID}" in refused(host, "libvirt_guest", host_uuid=UUID)
    assert f"{NAME} is another network" in refused(host, "libvirt_guest", network_uuid=OTHER_NETWORK_UUID)
    guests = host.get()["guests"]
    own = guests[NAME]
    for change, shown in (
        ({"snapshots": ["before-upgrade"]}, "the guest has snapshots: before-upgrade"),
        ({"checkpoints": ["c1"]}, "the guest has checkpoints: c1"),
        ({"saved": "yes"}, "the guest has a saved state"),
        ({"xml": own["xml"].replace(f"{host.folder}/disk", "/srv/disk")}, "is not in its own folder"),
        ({"xml": own["xml"].replace("device='cdrom'", "device='disk'")}, "Expected one disk"),
        ({"xml": own["xml"].replace("<boot ", "<nvram>/x</nvram><boot ")}, "UEFI variables or a TPM"),
        ({"xml": own["xml"].replace(f"network='{NAME}'", "network='default'")}, f"is not on the network {NAME} alone"),
    ):
        host.set(guests={**guests, NAME: {**own, **change}})
        assert shown in refused(host, "libvirt_guest"), change
    overlay = guests[OTHER]["live"].replace(
        "<target dev='vda'",
        f"<backingStore type='file'><source file='{host.folder}/disk.qcow2'/></backingStore><target dev='vda'",
    )
    host.set(guests={**guests, OTHER: {**guests[OTHER], "live": overlay}})
    assert f"the guest {OTHER_UUID} uses files in" in refused(host, "libvirt_guest")
    host.set(guests={OTHER: guests[OTHER], "agent-renamed": own})
    assert f"the guest {UUID} is not {NAME}" in refused(host, "libvirt_guest")
    host.set(guests={OTHER: guests[OTHER]})
    assert "it holds: disk.qcow2, network-config.yml, user-data.yml" in refused(host, "libvirt_guest")


def test_the_guest_probe_refuses_a_link_in_the_folder(host) -> None:
    (host.folder / "disk.qcow2").unlink()
    (host.folder / "disk.qcow2").symlink_to(host.images / OTHER / "disk.qcow2")
    assert "is a link or not a plain file" in refused(host, "libvirt_guest")


def test_the_network_probe_refuses_what_it_does_not_know(host) -> None:
    assert f"this is the host {HOST_UUID}" in refused(host, "libvirt_network", host_uuid=UUID)
    assert f"{NAME} is another network ({NETWORK_UUID})" in refused(host, "libvirt_network", uuid=UUID)
    assert f"the network {OTHER} also uses {OTHER_BRIDGE}" in refused(
        host, "libvirt_network", name="agent-new", uuid=UUID, bridge=OTHER_BRIDGE, table=OTHER_TABLE
    )
    record = host.guards / "networks.json"
    networks = json.loads(record.read_text())
    record.write_text(json.dumps({**networks, NAME: {"bridge": BRIDGE, "table": OTHER_TABLE}}))
    assert f"has other values for {NAME}" in refused(host, "libvirt_network")
    record.write_text(json.dumps({**networks, OTHER: networks[NAME]}))
    assert f"gives {OTHER} the same bridge or guard" in refused(host, "libvirt_network")
    record.write_text(json.dumps(networks))
    definition = host.guards / f"{NAME}.xml"
    definition.write_text(definition.read_text().replace(NETWORK_UUID, UUID))
    assert "was saved for another network" in refused(host, "libvirt_network")


# The clean shutdown moved out of connected.yml into shutdown.yml, which the teardown uses too.
@pytest.mark.parametrize(
    ("wanted", "found", "changes"),
    [
        ("stopped", "running", [f"shutdown {NAME}"]),
        ("restarted", "running", [f"shutdown {NAME}"]),
        ("started", "running", []),
        ("stopped", "shut off", []),
    ],
)
def test_the_connected_stop_still_shuts_the_guest_down(host, wanted, found, changes) -> None:
    folder = host.roles / "libvirt_guest/tasks/state"
    block = yaml.safe_load((folder / "connected.yml").read_text())[-1]["block"]
    step = [task for task in block if task["name"] == "Shut the exact guest down cleanly, with no forced stop"]
    (folder / "one_step.yml").write_text(yaml.safe_dump(step))
    (folder.parent / "one_step.yml").write_text(
        yaml.safe_dump([{"ansible.builtin.include_tasks": "state/one_step.yml"}])
    )
    host.edit("guests", NAME, state=found)
    task = {
        "ansible.builtin.include_role": {
            "name": "cookscodeinc.utils.libvirt_guest",
            "tasks_from": "one_step.yml",
        },
        "vars": {**GUEST, "libvirt_guest_state": wanted, "libvirt_guest_connected_before": {"state": found}},
    }
    done = host.ansible([{"hosts": "localhost", "gather_facts": False, "tasks": [task]}])
    assert done.returncode == 0, done.stdout[-3000:]
    assert host.get()["changes"] == changes


def test_neither_role_removes_anything_by_default() -> None:
    for role in ("libvirt_guest", "libvirt_network"):
        defaults = yaml.safe_load((Path(ROOT) / "roles" / role / "defaults/main.yml").read_text())
        assert defaults[f"{role}_teardown_approved"] is False
        assert defaults[f"{role}_expected_uuid"] == ""


def test_a_guest_on_a_network_of_the_caller_is_removed_with_its_mark(tmp_path, monkeypatch) -> None:
    """Names without agent-, and guest-uuid in the folder; the caller's network stays, and nobody else's guest changes."""
    monkeypatch.setattr("libvirt_standins.NAME", "web-1")
    host = Host(tmp_path)
    (host.folder / "guest-uuid").write_text(UUID)
    state, _ = host.snapshot()
    names = {"libvirt_guest_name": "web-1", "libvirt_guest_network": "web-1"}
    rc, output, _ = teardown(host, "libvirt_guest", **names)
    assert rc != 0 and "is not an agent VM's name" in output and host.snapshot()[0] == state
    caller = names | {"libvirt_guest_name_prefix": "", "libvirt_guest_network_from_caller": True}
    rc, output, _ = teardown(host, "libvirt_guest", **caller)
    assert rc == 0, output[-3000:]
    assert not host.folder.exists() and list(host.snapshot()[0]["guests"]) == [OTHER]
    assert host.snapshot()[0]["networks"] == state["networks"]
