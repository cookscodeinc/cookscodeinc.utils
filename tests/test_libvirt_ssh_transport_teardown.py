# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""libvirt_ssh_transport removed completely, and looked at before: the states teardown and teardown_probe.

The real role runs under real Ansible on the stand-in host of libvirt_standins.py, with stand-ins for systemctl, id and
runuser. It has a second transport, of another guest, that must never change. In the role's copy only the fixed places
differ: the units' folder, /home, the owner "root" (the account that runs the test) and the path of runuser. The first two
lie in the folder "stand_in" of the host, so several hosts can be in one run of the role.
"""

import hashlib
import json
import os
import re
import shutil
import socket
import sys
from pathlib import Path

import pytest
from jinja2 import Environment, StrictUndefined

from disk_standins import PATH, ROOT, Machine, Outcome, executable, side_by_side
from libvirt_standins import HOST_UUID, NETWORK_UUID, UUID, Host

ROLE = ROOT / "roles/libvirt_ssh_transport"
UNIT, OTHER_UNIT, USER = "cookscodeinc-agent-example", "cookscodeinc-agent-other", "test-agent"
ADDRESS, OTHER_ADDRESS = "192.0.2.34", "192.0.2.50"
UID = 4242
GID = os.getgid() or 4243  # the role takes no account of root's group
SYSTEMCTL = '''#!{python}
"""systemctl of the stand-in host: units.json holds what systemd has loaded, the units' folder what is installed."""
import json, os, pathlib, sys

home = pathlib.Path(__file__).resolve().parents[1]
state = home / "units.json"
host = json.loads(state.read_text())
args = [a for a in sys.argv[1:] if a not in ("--all", "--no-pager")]
asked = [a.split("=")[1] for a in args if a.startswith("--property=")]
command, *names = [a for a in args if not a.startswith("--")]


def end(text="", code=0):
    state.write_text(json.dumps(host))
    print(text)
    sys.exit(code)


if command != "show":
    host["calls"].append(" ".join([command, *names]))
    if host["fail"] == host["calls"][-1]:
        host["fail"] = ""
        end("", 1)
if command == "daemon-reload":
    for name in [n for n in host["units"] if not (home / "units" / n).exists()]:
        del host["units"][name]
    end()
name = names[0]
file, unit = home / "units" / name, host["units"].get(name)
if command == "show":
    known = unit is not None or file.exists()
    unit = unit or {}
    values = {
        "Id": name,
        "LoadState": "loaded" if known else "not-found",
        "ActiveState": unit.get("active", "inactive"),
        "FragmentPath": str(file) if known else "",
        "DropInPaths": unit.get("override", ""),
        "UnitFileState": unit.get("boot", "disabled") if file.exists() else "",
    }
    wanted = asked or list(values)
    end("\\n".join(values[key] if "--value" in args else key + "=" + values[key] for key in wanted))
if command == "stop":
    for each in (name, name.replace(".socket", ".service")):  # the service requires its socket
        if host["units"][each]["active"] == "active":
            host["units"][each]["active"] = "inactive"
            if host["units"][each]["path"]:
                pathlib.Path(host["units"][each]["path"]).unlink()  # RemoveOnStop
    end()
if command == "reset-failed":
    unit["active"] = "inactive"
    end()
sys.exit("unknown command: " + command)
'''
ID = """#!/bin/sh
[ "$2" = {user} ] || {{ echo "id: '$2': no such user" >&2; exit 1; }}
case $1 in -u) echo {uid} ;; -g) echo {gid} ;; *) exit 64 ;; esac
"""
RUNUSER = """#!/bin/sh
echo "$@" >> "$(dirname "$0")/../runuser"
[ "$1 $2 $3" = "-u {user} --" ] || exit 64
shift 3
exec "$@"
"""


CALL = {"ansible.builtin.include_role": {"name": "cookscodeinc.utils.libvirt_ssh_transport"}}


class Transport(Host):
    def __init__(self, directory: Path):
        super().__init__(directory)
        self.units, self.home = directory / "units", directory / "home" / USER
        self.units.mkdir()
        self.home.mkdir(parents=True)
        for name, text in (
            ("systemctl", SYSTEMCTL.replace("{python}", sys.executable)),
            ("id", ID.format(user=USER, uid=UID, gid=GID)),
            ("runuser", RUNUSER.format(user=USER)),
        ):
            executable(self.programs / name, text)
        self.digests: dict[tuple[str, str], str] = {}
        loaded = {}
        for unit, address in ((UNIT, ADDRESS), (OTHER_UNIT, OTHER_ADDRESS)):
            path = self.socket(unit)
            for kind in ("socket", "service"):
                file = self.units / f"{unit}.{kind}"
                file.write_text(self.render(kind, unit, address))
                file.chmod(0o644)
                loaded[file.name] = {"active": "active", "path": str(path) if kind == "socket" else ""}
            self.listen(path)
        self.systemd(units=loaded, calls=[], fail="")

    def _install_roles(self) -> None:
        super()._install_roles()
        role = self.roles / ROLE.name
        shutil.copytree(ROLE, role)
        places = {
            '"^/home/': '"^" ~ stand_in ~ "/home/',
            'startswith("/home/"': 'startswith(stand_in ~ "/home/"',
            "'FragmentPath=/etc/systemd/system/'": "'FragmentPath=' ~ stand_in ~ '/units/'",
            "/etc/systemd/system/{{": "{{ stand_in }}/units/{{",
            "/usr/sbin/runuser": "runuser",
            "stat.uid == 0": f"stat.uid == {os.getuid()}",
            "stat.gid == 0": f"stat.gid == {os.getgid()}",
        }
        seen = set()
        for path in (role / "tasks").glob("*.yml"):
            text = path.read_text()
            for place, instead in places.items():
                if place in text:
                    seen.add(place)
                    text = text.replace(place, instead)
            assert not re.search(r"(?<!stand_in ~ \")/home/|/etc/systemd|/usr/sbin", text), (
                f"{path.name}: another fixed place"
            )
            path.write_text(text)
        assert seen == set(places), "a fixed place has another name now"

    def socket(self, unit: str) -> Path:
        return self.dir / "home" / USER / f".{unit}.sock"

    def listen(self, path: Path) -> None:
        """A real socket file as systemd makes it: root's, for the account's group."""
        here = os.getcwd()
        os.chdir(path.parent)  # a socket's whole path is too long for bind
        try:
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(path.name)
        finally:
            os.chdir(here)
        if os.getgid() != GID:
            os.chown(path, -1, GID)
        path.chmod(0o660)

    def render(self, kind: str, unit: str, address: str) -> str:
        values = {
            "libvirt_ssh_transport_name": unit,
            "libvirt_ssh_transport_guest_address": address,
            "libvirt_ssh_transport_socket_path": str(self.socket(unit)),
            "libvirt_ssh_transport_controller_user": USER,
        }
        template = (ROLE / f"templates/transport.{kind}.j2").read_text()
        return Environment(undefined=StrictUndefined, keep_trailing_newline=True).from_string(template).render(values)

    def systemd(self, **values: object) -> dict:
        path = self.dir / "units.json"
        state = {**(json.loads(path.read_text()) if path.exists() else {}), **values}
        path.write_text(json.dumps(state))
        return state

    def unit(self, kind: str, **values: object) -> None:
        units = self.systemd()["units"]
        units[f"{UNIT}.{kind}"].update(values)
        self.systemd(units=units)

    def everything(self) -> tuple:
        """What a look and a refused run must leave alone: every unit, every file and the rest of the host."""
        files = {
            str(path.relative_to(self.dir)): path.read_bytes() if path.is_file() else path.lstat().st_mode
            for top in (self.units, self.home)
            for path in sorted(top.rglob("*"))
        }
        return self.snapshot(), self.systemd()["units"], files

    def settings(self, state: str, **more: object) -> dict[str, object]:
        """What a call of the role is given."""
        given = {
            "state": state,
            "name": UNIT,
            "socket_path": str(self.socket(UNIT)),
            "controller_user": USER,
            "controller_uid": UID,
            "controller_gid": GID,
            "guest_address": ADDRESS,
            "expected_host_uuid": HOST_UUID,
            "expected_guest_uuid": UUID,
            "expected_network_uuid": NETWORK_UUID,
            **{f"{kind}_sha256": sha256(self.render(kind, UNIT, ADDRESS)) for kind in ("socket", "service")},
            **more,
        }
        return {f"libvirt_ssh_transport_{name}": value for name, value in given.items()} | {
            "libvirt_network_expected_uuid": NETWORK_UUID,
            "libvirt_network_expected_host_uuid": given["expected_host_uuid"],
            "libvirt_network_expected_guest_uuid": UUID,
            "stand_in": str(self.dir),
        }

    def run(self, state: str, *options: str, hold: bool = True, **more: object) -> tuple[int, str, int]:
        """One call of the role; the exit code, what it said and how many tasks changed something."""
        role = {**CALL, "vars": self.settings(state, **more)}
        found = "{{ libvirt_ssh_transport_teardown_found | default('nothing was looked for') | to_json }}"
        tell = {"ansible.builtin.copy": {"dest": str(self.dir / "found"), "content": found}, "check_mode": False}
        tell["changed_when"] = False
        (self.dir / "found").unlink(missing_ok=True)
        play = {"hosts": "localhost", "gather_facts": False, "tasks": [role, tell]}
        done = self.ansible([play], *options, hold=hold)
        changed = re.search(r"localhost\s*:\s*ok=\d+\s+changed=(\d+)", done.stdout)
        said = " ".join((done.stdout + done.stderr).split())
        return done.returncode, said, int(changed.group(1)) if changed else -1

    def teardown(self, *options: str, hold: bool = True, **more: object) -> tuple[int, str, int]:
        approved = {"lifecycle_approved": True, "teardown_approved": True, **more}
        return self.run("teardown", *options, hold=hold, **approved)

    def found(self) -> dict:
        return json.loads((self.dir / "found").read_text())

    def mine(self) -> list[str]:
        """Every trace of this transport: files, the socket and what systemd still knows."""
        files = [path.name for top in (self.units, self.home) for path in top.iterdir() if UNIT in path.name]
        return sorted([*files, *(f"loaded {name}" for name in self.systemd()["units"] if UNIT in name)])


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.fixture
def host(tmp_path: Path) -> Transport:
    return Transport(tmp_path)


def all_files(host: Transport) -> list[str]:
    return [str(host.units / f"{UNIT}.socket"), str(host.units / f"{UNIT}.service"), str(host.socket(UNIT))]


def test_a_teardown_leaves_nothing_of_the_transport_and_the_other_one_alone(host: Transport) -> None:
    state, units, files = host.everything()
    rc, said, _ = host.teardown()
    assert rc == 0, said[-3000:]
    assert host.mine() == [] and not (host.dir / "runuser").exists()
    # The socket first: nobody comes in any more when the service ends. Both before their files go.
    assert host.systemd()["calls"] == [f"stop {UNIT}.socket", "daemon-reload"]
    left = host.everything()
    assert left[0] == state
    assert left[1] == {name: unit for name, unit in units.items() if UNIT not in name}
    assert left[2] == {name: content for name, content in files.items() if UNIT not in name} and len(left[2]) == 3

    host.systemd(calls=[])
    rc, said, changed = host.teardown()
    assert (rc, changed) == (0, 0), said[-3000:]
    assert host.everything() == left and host.systemd()["calls"] == []


@pytest.mark.parametrize("how", ["the probe", "check mode"])
def test_a_look_lists_all_of_it_and_changes_nothing(host: Transport, how: str) -> None:
    """Without the lock; the probe without an approval too."""
    before = host.everything()
    look = host.run("teardown_probe", hold=False) if how == "the probe" else host.teardown("--check", hold=False)
    assert (look[0], look[2]) == (0, 0), look[1][-3000:]
    assert host.found() == {"files": all_files(host), "units": ["socket", "service"], "loaded": []}
    assert host.everything() == before and host.systemd()["calls"] == []


def write(host: Transport, name: str, text: str) -> None:
    (host.units / name).write_text(text)


def plain_file(host: Transport) -> None:
    """With the owner, group and mode of the socket: only what it is differs."""
    host.socket(UNIT).unlink()
    host.socket(UNIT).write_text("notes")
    if os.getgid() != GID:
        os.chown(host.socket(UNIT), -1, GID)
    host.socket(UNIT).chmod(0o660)


def without_units(host: Transport) -> None:
    for kind in ("socket", "service"):
        (host.units / f"{UNIT}.{kind}").unlink()
    host.systemd(units={name: unit for name, unit in host.systemd()["units"].items() if UNIT not in name})


# What is wrong on the host, the settings that differ, and what the refusal says.
WRONG = {
    "a unit somebody changed": (
        lambda host: write(host, f"{UNIT}.socket", host.render("socket", UNIT, ADDRESS) + "Backlog=1\n"),
        {},
        f"/units/{UNIT}.socket is not the file the settings describe (another content, owner or mode)",
    ),
    "a socket of this name that leads to another guest": (
        lambda host: write(host, f"{UNIT}.service", host.render("service", UNIT, OTHER_ADDRESS)),
        {},
        f"/units/{UNIT}.service is not the file the settings describe",
    ),
    "a unit others may write": (
        lambda host: (host.units / f"{UNIT}.service").chmod(0o666),
        {},
        f"/units/{UNIT}.service is not the file the settings describe",
    ),
    "another guest's socket": (
        lambda host: None,
        {"name": OTHER_UNIT},
        f"for {USER} that leads to {ADDRESS}",
    ),
    "an override": (
        lambda host: host.unit("service", override="/etc/x.conf"),
        {},
        f"systemd does not use {UNIT}.service as it was installed",
    ),
    "a socket that starts at boot": (
        lambda host: host.unit("socket", boot="enabled"),
        {},
        f"systemd does not use {UNIT}.socket as it was installed",
    ),
    "something else at the socket's path": (plain_file, {}, "is not a socket of root for the group of"),
    "a socket others may use": (
        lambda host: host.socket(UNIT).chmod(0o666),
        {},
        "is not a socket of root for the group of",
    ),
    "a socket without units": (without_units, {}, "nothing proves whose it is"),
    "another host": (lambda host: None, {"expected_host_uuid": UUID}, f"this is the host {HOST_UUID}, not {UUID}"),
    "an account with other numbers": (
        lambda host: None,
        {"controller_uid": UID + 1},
        f"the account {USER} is not on this host with the numbers {UID + 1} and {GID}",
    ),
    "a name with a line break": (lambda host: None, {"name": UNIT + "\n"}, "do not fit together"),
    "a path with a line break": (
        lambda host: None,
        {"socket_path": "a line break"},
        "do not fit together",
    ),
}


# The states that need both units, and here find one of them missing. A removal may find that.
OTHERS = ["inspect", "recover", "stopped"]


@pytest.fixture(scope="module")
def refused(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], tuple[Transport, tuple, Outcome]]:
    """Everything that must be refused, each on a host of its own in one run of the role: the host, what was there before,
    and what the role did."""
    top = tmp_path_factory.mktemp("refused")
    hosts: dict[tuple[str, str], Transport] = {}
    calls: dict[tuple[str, str], dict[str, object]] = {}
    for case, (make, given, _) in WRONG.items():
        for state in ("teardown_probe", "teardown"):
            here = hosts[case, state] = Transport(new_folder(top / f"wrong-{len(hosts)}"))
            make(here)
            more = {"socket_path": f"{here.socket(UNIT)}\n"} if "socket_path" in given else given
            approved = {"lifecycle_approved": True, "teardown_approved": True} if state == "teardown" else {}
            calls[case, state] = here.settings(state, **approved, **more)
    for state in OTHERS:
        for case in ("a unit is missing", "no sign-in"):
            here = hosts[case, state] = Transport(new_folder(top / f"other-{len(hosts)}"))
            one_file_left(here, "service")
            enrolled = {
                "enrolled_identity_file": f"{here.home}/key",
                "enrolled_known_hosts": f"{here.home}/known_hosts",
                "enrolled_guest_user": "tester",
            }
            given = enrolled if case == "a unit is missing" else {}
            calls[case, state] = here.settings(state, lifecycle_approved=True, **given)
    before = {key: here.everything() for key, here in hosts.items()}
    machines = {
        here.dir.name: Machine(
            here.dir,
            {
                **calls[key],
                "libvirt_guest_directory": str(here.folder),
                "libvirt_network_guard_dir": str(here.guards),
            },
            {"PATH": f"{here.programs}:{PATH}", "FAKE_HOST": str(here.state)},
        )
        for key, here in hosts.items()
    }
    one = next(iter(hosts.values()))  # its copy of the roles, with its lock
    with one.locked(True):
        done = side_by_side(top, {"tasks": [CALL]}, machines, env={"ANSIBLE_COLLECTIONS_PATH": str(one.collections)})
    return {key: (here, before[key], done[here.dir.name]) for key, here in hosts.items()}


def new_folder(path: Path) -> Path:
    path.mkdir()
    return path


def nothing_changed(refusal: tuple[Transport, tuple, Outcome], reason: str) -> None:
    host, before, done = refusal
    said = " ".join(done.out.split())
    assert (done.rc, done.changed) == (1, 0) and reason in said, said[-3000:]
    assert host.everything() == before and host.systemd()["calls"] == []


@pytest.mark.parametrize("state", ["teardown_probe", "teardown"])
@pytest.mark.parametrize("case", WRONG)
def test_what_is_not_exactly_this_transport_stops_it_with_nothing_changed(refused, case: str, state: str) -> None:
    nothing_changed(refused[case, state], WRONG[case][2])


@pytest.mark.parametrize("missing", ["lifecycle_approved", "teardown_approved", "the lock"])
def test_a_teardown_needs_both_approvals_and_the_hosts_lock(host: Transport, missing: str) -> None:
    before = host.everything()
    rc, said, changed = host.teardown(hold=missing != "the lock", **({missing: False} if "_" in missing else {}))
    reason = "lifecycle lock is not held" if missing == "the lock" else "teardown has no approval"
    assert (rc, changed) == (2, 0) and reason in said, said[-3000:]
    assert host.everything() == before


def one_file_left(host: Transport, kind: str) -> None:
    host.unit("socket", active="inactive")
    host.unit("service", active="inactive")
    host.socket(UNIT).unlink()
    (host.units / f"{UNIT}.{kind}").unlink()


@pytest.mark.parametrize(
    "cut",
    [
        f"stop {UNIT}.socket",
        "file of the socket",
        "file of the service",
        "file of the socket, then a restart of the host",
        "daemon-reload",
    ],
)
def test_a_teardown_that_was_cut_off_is_finished_by_the_next_one(host: Transport, cut: str) -> None:
    if cut.startswith("file"):
        kind = cut.split(",", maxsplit=1)[0].removeprefix("file of the ")
        one_file_left(host, kind)
        if "restart" in cut:
            # systemd has never heard of the unit whose file is gone, and would refuse to stop it.
            units = host.systemd()["units"]
            del units[f"{UNIT}.{kind}"]
            host.systemd(units=units)
    else:
        host.systemd(fail=cut)
        rc, said, _ = host.teardown()
        assert rc == 2, said[-3000:]
        assert host.mine(), "it was cut off with something left"
    if cut == "daemon-reload":
        # Both files are gone, and systemd still knows both units: the look says so.
        rc, said, _ = host.run("teardown_probe")
        assert rc == 0 and host.found() == {"files": [], "units": [], "loaded": ["socket", "service"]}, said[-3000:]
    rc, said, _ = host.teardown()
    assert rc == 0, said[-3000:]
    assert host.mine() == []


def test_a_socket_file_that_a_power_cut_left_is_deleted_by_the_account_not_by_root(host: Transport) -> None:
    """Nothing ran since the host started again, so no stop removes the file."""
    host.unit("socket", active="inactive")
    host.unit("service", active="inactive")
    rc, said, _ = host.teardown()
    assert rc == 0, said[-3000:]
    assert host.mine() == []
    assert (host.dir / "runuser").read_text().split() == ["-u", USER, "--", "rm", "-f", "--", str(host.socket(UNIT))]


def test_a_unit_that_had_failed_goes_too_and_systemd_forgets_the_failure(host: Transport) -> None:
    host.unit("service", active="failed")
    rc, said, _ = host.teardown()
    assert rc == 0, said[-3000:]
    assert f"reset-failed {UNIT}.service" in host.systemd()["calls"] and host.mine() == []


def test_a_unit_that_does_not_stop_keeps_its_files(host: Transport) -> None:
    host.unit("service", active="deactivating")
    rc, said, _ = host.teardown()
    assert rc == 2 and f"{UNIT}.service did not stop (it is deactivating)" in said, said[-3000:]
    assert all((host.units / f"{UNIT}.{kind}").exists() for kind in ("socket", "service"))


@pytest.mark.parametrize("state", OTHERS)
def test_the_other_states_still_need_both_units(refused, state: str) -> None:
    """Only a removal, and an installation, may find one of them missing."""
    nothing_changed(refused["a unit is missing", state], f"/units/{UNIT}.service is missing")
    # And a sign-in, which a removal does not need.
    nothing_changed(refused["no sign-in", state], "do not fit together")
