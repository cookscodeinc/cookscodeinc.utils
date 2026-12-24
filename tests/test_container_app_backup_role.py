# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The role container_app_backup, run with real Ansible on the small machine of backup_standins.py.

The systemctl stand-in runs the installed unit's own commands, so what is tested is what the timer would run.
"""

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from backup_standins import IMAGE_ID, ROOT, Host, tree

ROLE = ROOT / "roles/container_app_backup"
NAME = "cookscodeinc.utils.container_app_backup"
INSTALLED = [
    "config/config.json",
    "install/backup.py",
    "units/example-backup-start-again.service",
    "units/example-backup.service",
    "units/example-backup.timer",
]
# The role of an app, as cookscodeinc.docker has them: it hands over its values and names its own proof, which finds a
# file of its own role and lets the app's image work on the restored copy.
INCLUDE = "ansible.builtin.include_role"
ACCEPT: list[dict[str, Any]] = [
    {
        INCLUDE: {"name": NAME, "tasks_from": "prove_restore"},
        "vars": {"container_app_backup_proof": "backup/proof.yml"},
    }
]
PROOF: list[dict[str, Any]] = [
    {
        "ansible.builtin.copy": {
            "content": "{{ container_app_backup_restored | to_json }}",
            "dest": "{{ container_app_backup_paths.units | dirname }}/restored.json",
            "mode": "0600",
        },
        "changed_when": False,
    },
    {
        INCLUDE: {"name": NAME, "tasks_from": "run_without_network"},
        "vars": {
            "container_app_backup_run_image": "{{ container_app_backup_restored.image_id }}",
            "container_app_backup_run_user": "1000:1000",
            "container_app_backup_run_volume": "{{ container_app_backup_restored.path }}/data:/srv/example",
            "container_app_backup_run_environment": {"EXAMPLE_B": "2", "EXAMPLE_A": "1"},
            "container_app_backup_run_command": ["example", "check", "--all"],
        },
    },
    {
        "ansible.builtin.assert": {
            "that": "lookup('ansible.builtin.file', 'what-the-app-knows.txt') == wanted | default('mine')",
            "fail_msg": "the app's own proof fails",
        }
    },
]


def new_host(top: Path) -> Host:
    made = Host(top)
    made.variables.update(
        container_app_backup_app="Example",
        container_app_backup_unit="example-backup",
        container_app_backup_dir=str(made.backups),
        container_app_backup_min_free_gib=0,
        container_app_backup_project=str(made.deployment),
        container_app_backup_service="web",
        container_app_backup_answers_url=made.url,
        container_app_backup_sources=made.settings["sources"],
        container_app_backup_host_paths=made.settings["host_paths"],
        container_app_backup_database=made.settings["database"],
    )
    example = top / "collections/ansible_collections/standin/test/roles/example"
    (example / "tasks/backup").mkdir(parents=True)
    (example / "files").mkdir()
    (example / "tasks/backup_accept.yml").write_text(json.dumps(ACCEPT))
    (example / "tasks/backup/proof.yml").write_text(json.dumps(PROOF))
    (example / "files/what-the-app-knows.txt").write_text("mine")
    return made


@pytest.fixture(scope="module")
def after_the_role(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Host]:
    top = tmp_path_factory.mktemp("installed") / "host"
    top.mkdir()
    made = new_host(top)
    code, said = role(made)
    assert code == 0, said
    made.keep()
    yield made
    made.close()


# Many tests begin with the same first run of the role. They share that run: with this mark, "host" is the host as the
# run left it, whatever the test before did.
installed = pytest.mark.parametrize("host", ["installed"], indirect=True)


@pytest.fixture
def host(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Host]:
    """A new host; or the one of the mark "installed"."""
    if hasattr(request, "param"):
        shared = request.getfixturevalue("after_the_role")
        shared.back()
        yield shared
        return
    made = new_host(tmp_path)
    yield made
    made.close()


def role(host: Host, *entry_points: str, check: bool = False, **changes: Any) -> tuple[int, str]:
    """Run entry points of the role; "proof" is the acceptance of the app's role above."""
    proof = {INCLUDE: {"name": "standin.test.example", "tasks_from": "backup_accept"}}
    tasks = [proof if e == "proof" else {INCLUDE: {"name": NAME, "tasks_from": e}} for e in entry_points or ["main"]]
    code, said = host.play(tasks, check=check, **{f"container_app_backup_{k}": v for k, v in changes.items()})
    return code, " ".join(said.split())


def backup_now(host: Host) -> str:
    """What the timer starts; the name of the backup."""
    done = subprocess.run(
        [str(host.bin / "systemctl"), "start", "example-backup.service"], env=host.environment, check=False
    )
    assert done.returncode == 0
    return host.names()[-1]


def test_present_installs_the_timer_and_a_repeat_changes_nothing(host: Host) -> None:
    code, said = role(host, time="03:15", keep_days=30)
    assert code == 0, said
    assert host.files() == INSTALLED
    assert (host.top / "packages.log").read_text() == "rsync\n"
    assert host.backups.stat().st_mode & 0o777 == 0o700
    assert (host.top / "config").stat().st_mode & 0o777 == 0o700
    assert (host.top / "config/config.json").stat().st_mode & 0o777 == 0o600
    config = json.loads((host.top / "config/config.json").read_text())
    assert (config["keep_days"], config["min_free_gib"], config["longest_stop_seconds"]) == (30, 0, 1800)
    assert config["own"] == [host.paths["config"], host.paths["state"]]
    timer = (host.units / "example-backup.timer").read_text()
    assert "OnCalendar=*-*-* 03:15:00" in timer and "Persistent=true" in timer
    assert any("daemon-reload" in call for call in host.systemctl())
    state = json.loads((host.top / "systemd.json").read_text())
    assert state["example-backup.timer"] == {"active": True, "enabled": True}
    assert state["example-backup-start-again.service"] == {"active": False, "enabled": True}
    # The owner of the host sees when the next one runs, by the host's own clock.
    assert "runs at Thu 2026-01-01 04:30:00 PST (this host's clock and time zone), and then every day at 03:15" in said
    # Installing makes no backup and does not touch the app.
    assert host.names() == [] and host.calls("docker") == []

    code, said = role(host, time="03:15", keep_days=30)
    assert code == 0 and "changed=0" in said, said
    assert not any("daemon-reload" in call for call in host.systemctl())


def test_check_mode_reports_and_changes_nothing(host: Host) -> None:
    """Also of the proof: it makes no backup."""
    code, said = role(host, "main", "proof", check=True)
    assert code == 0 and "changed=0" not in said and "proof passed" not in said, said
    assert host.files() == [] and not host.backups.exists() and host.calls("docker") == []


def settings(unit: Path) -> list[str]:
    return [line for line in unit.read_text().splitlines() if line and not line.startswith("#")]


@installed
def test_the_units_go_on_trying_and_do_not_hide_a_missing_disk(host: Host) -> None:
    service = settings(host.units / "example-backup.service")
    program = f"/usr/bin/python3 -I {host.top}/install/backup.py"
    config = f"{host.top}/config/config.json"
    assert f"ExecStart={program} run {config}" in service
    assert f"ExecStopPost={program} start-again {config}" in service
    assert "OnFailure=example-backup-start-again.service" in service and "Requires=docker.service" in service
    assert not [line for line in service if line.startswith(("ProtectSystem", "ReadWritePaths", "RequiresMounts"))]
    again = settings(host.units / "example-backup-start-again.service")
    assert f"ConditionPathExists={host.top}/state/stopped" in again and "WantedBy=multi-user.target" in again
    assert "Restart=on-failure" in again and "RestartSec=1min" in again
    # Behind Docker at boot, and nothing else about Docker: test_starting_the_app_again_never_starts_docker.
    assert [line for line in again if "docker" in line] == ["After=docker.service"]
    # systemd's own opinion of the three, where it is installed.
    if shutil.which("systemd-analyze"):
        (host.units / "docker.service").write_text("[Service]\nExecStart=/bin/true\n")
        done = subprocess.run(
            ["systemd-analyze", "verify", *(str(host.units / Path(name).name) for name in INSTALLED[2:])],
            env={**os.environ, "SYSTEMD_UNIT_PATH": f"{host.units}:"},
            capture_output=True,
            text=True,
            check=False,
        )
        assert [line for line in done.stderr.splitlines() if "example-backup" in line] == [], done.stderr


def started_with(host: Host, unit: str) -> set[str]:
    """The units that the real systemd would start for this one. Its test mode only computes that and ends."""
    done = subprocess.run(
        ["systemd", "--test", "--system", "--no-pager", f"--unit={unit}"],
        env={**os.environ, "SYSTEMD_UNIT_PATH": f"{host.units}:"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return set(re.findall(r"Action: (\S+) -> start", done.stdout))


@pytest.mark.skipif(shutil.which("systemd") is None, reason="systemd is not installed here")
@installed
def test_starting_the_app_again_never_starts_docker(host: Host) -> None:
    """A failed backup starts this unit. If that made a start job for Docker too, it would cancel a "systemctl stop
    docker" that is going on: systemd never keeps a stop and a start of one unit. At boot Docker starts by itself."""
    again = "example-backup-start-again.service"
    docker = "[Service]\nExecStart=/bin/true\n[Install]\nWantedBy=multi-user.target\n"
    (host.units / "docker.service").write_text(docker)
    jobs = started_with(host, again)
    assert again in jobs and "docker.service" not in jobs
    boot = host.units / "multi-user.target.wants"
    boot.mkdir()
    for name in (again, "docker.service"):
        (boot / name).symlink_to(host.units / name)
    assert {again, "docker.service"} <= started_with(host, "multi-user.target")


def test_the_run_waits_for_the_backup_disk(host: Host) -> None:
    """The unit names the mount point; the templates are rendered by the real role on a machine without that disk."""
    disk = host.backups.parent
    code, said = role(host, mount_point=str(disk))
    assert code != 0 and f"THE BACKUP DISK IS MISSING: nothing is mounted on {disk}, the disk that holds the" in said
    assert f"backups of Example ({host.backups}). This step changed nothing" in said
    assert f"mount it on {disk}, and run this again" in said
    # And that is true: no file, no unit, no folder, and the app was not even asked.
    assert "changed=0" in said and host.files() == [] and not host.state.exists() and not disk.exists()
    assert host.systemctl() == [] and host.calls("docker") == [] and host.runs
    # A real mount point (this one always is) passes the same check.
    code, said = role(host, mount_point="/", dir="/nowhere/backups", check=True)
    assert "THE BACKUP DISK IS MISSING" not in said
    tasks = [
        {
            "ansible.builtin.template": {
                "src": str(ROLE / "templates/backup.service.j2"),
                "dest": str(host.units / "example-backup.service"),
            }
        }
    ]
    code, said = host.play(
        tasks,
        container_app_backup_mount_point="/mnt/disk",
        __container_app_backup_config_file="/etc/example-backup/config.json",
        __container_app_backup_start_again="example-backup-start-again.service",
    )
    assert code == 0, said
    assert "RequiresMountsFor=/mnt/disk" in settings(host.units / "example-backup.service")


WRONG: list[dict[str, Any]] = [
    {"state": "sometimes"},
    {"app": ""},
    {"unit": "example"},
    {"unit": "../example-backup"},
    {"time": "25:00"},
    {"time": "4:30"},
    {"keep_days": 0},
    {"min_free_gib": -1},
    {"longest_stop_minutes": 0},
    {"dir": "/srv"},
    {"dir": "/srv/../etc/backups"},
    {"mount_point": "/mnt/other"},
    {"dir": "/mnt/disk/backups", "mount_point": "/mnt/disk/backups"},
    {"service": ""},
    {"answers_url": "127.0.0.1"},
    {"sources": []},
    {"sources": [{"name": "data"}]},
    {"sources": [{"name": "data", "path": "/srv/data", "volume": "data"}]},
    {"sources": [{"name": "data", "path": "/srv/a"}, {"name": "data", "path": "/srv/b"}]},
    {"database": {"source": "nowhere", "paths": ["app.db"], "table": "version"}},
    {"database": {"source": "data", "paths": ["../app.db"], "table": "version"}},
    {"accepted_links": ["data/link"]},
    {"container_engine": "podman"},
]


def not_refused(host: Host, cases: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Run the role once for each case in one playbook (a run of its own for each takes minutes) and return the cases
    that were not refused before anything was changed."""
    settings = {name: value for name, value in host.variables.items() if name != "container_app_backup_paths"}
    settings = {name: host.variables.pop(name) for name in settings if name.startswith("container_app_backup_")}
    tasks = [
        {
            "block": [
                {
                    "ansible.builtin.include_role": {"name": NAME},
                    "vars": {**settings, **{f"container_app_backup_{k}": v for k, v in case.items()}},
                }
            ],
            "rescue": [{"ansible.builtin.debug": {"msg": f"REFUSED-{number}: {{{{ ansible_failed_result.msg }}}}"}}],
        }
        for number, case in enumerate(cases)
    ]
    code, said = host.play(tasks)
    assert code == 0 and "Traceback" not in said, said
    assert host.files() == [] and not host.backups.exists() and "changed=0" in said
    return [case for number, case in enumerate(cases) if f"REFUSED-{number}: " not in said]


def test_wrong_settings_are_refused(host: Host) -> None:
    assert not_refused(host, WRONG) == []


def test_the_backup_folder_is_apart_from_what_removal_deletes(host: Host) -> None:
    places = [host.top / name for name in ("install", "config", "state", "deployment")]
    cases = [{"dir": str(folder)} for place in places for folder in (place, place / "backups")]
    # The app's folder below the backup folder.
    cases.append({"dir": str(host.top / "srv"), "project": str(host.top / "srv/app")})
    assert not_refused(host, cases) == []


@installed
def test_a_folder_of_another_app_never_replaces_the_settings_of_a_backup_that_works(host: Host) -> None:
    installed = {name: (host.top / name).read_bytes() for name in host.files()}
    host.systemctl()
    theirs, full = host.top / "disk/other-app", host.top / "disk/photos"
    for folder, file, content in ((theirs, ".backups-of", "Other\n"), (full, "one.jpg", "mine")):
        folder.mkdir()
        (folder / file).write_text(content)
    before = tree(host.top / "disk")
    cases = {
        theirs: f"{theirs} holds the backups of Other: Example needs another folder. This step changed nothing",
        full: f"{full} already holds other things (one.jpg)",
    }
    for folder, reason in cases.items():
        for check in (False, True):
            code, said = role(host, dir=str(folder), check=check)
            assert code != 0 and reason in said and "changed=0" in said, said
            # The reason, and not the program that was handed over to find it.
            assert "import sqlite3" not in said and '"cmd"' not in said
    assert {name: (host.top / name).read_bytes() for name in host.files()} == installed
    assert tree(host.top / "disk") == before and [c for c in host.systemctl() if c != "--version"] == []


@pytest.mark.parametrize("app", ["Forgejo", "Vikunja"])
def test_the_folder_the_owner_made_beforehand_is_taken_over(host: Host, app: str) -> None:
    """As the roles of both apps call this one: their names, their unit names, and a folder made before the first run."""
    names = {"app": app, "unit": f"cookscodeinc-{app.lower()}-backup"}
    host.backups.mkdir(parents=True)
    host.backups.chmod(0o755)
    above = host.backups.parent
    host.foreign(host.backups, above)
    (host.backups / "notes.txt").write_text("mine")
    code, said = role(host, **names)
    assert code != 0 and "changed=0" in said and host.files() == [] and host.systemctl() in ([], ["--version"]), said
    assert f"{app} backup: {host.backups} belongs to the account number 4242 and is not empty (notes.txt)." in said
    assert "Choose another backup folder" not in said and host.backups.stat().st_mode & 0o777 == 0o755
    (host.backups / "notes.txt").unlink()
    code, said = role(host, check=True, **names)
    assert code == 0 and host.backups.stat().st_mode & 0o777 == 0o755, said
    code, said = role(host, "main", "proof", **names)
    assert code == 0 and f"{app}'s own proof passed" in said and len(host.names()) == 1, said
    assert host.backups.stat().st_mode & 0o777 == 0o700
    assert json.loads((host.top / "foreign.json").read_text()) == [above.stat().st_ino]
    code, said = role(host, "main", "proof", **names)
    assert code == 0 and "changed=0" in said and len(host.names()) == 2, said


def test_an_old_host_is_refused_before_anything_is_changed(host: Host) -> None:
    host.environment["BACKUP_SYSTEMD"] = "systemd 239 (239-78.el8)"
    code, said = role(host)
    assert code != 0 and "needs Python 3.9 and systemd 244 or newer. This host has Python 3." in said
    assert "and systemd 239." in said and "changed=0" in said and host.files() == [] and host.systemctl() == []


def test_a_backup_is_made_restored_and_proven(host: Host) -> None:
    code, said = role(host, "main", "proof")
    assert code == 0, said
    (name,) = host.names()  # the stand-in is gone
    assert f"Backup {name} of Example in {host.backups} was made just now and restored into a stand-in" in said
    assert "Example's own proof passed" in said
    assert tree(host.backups / name / "data") == tree(host.volume)
    # What the app's own proof found, and the container it let work on the copy.
    stand_in = host.backups / ".stand-in"
    assert json.loads((host.top / "restored.json").read_text()) == {
        "name": name,
        "path": str(stand_in),
        "database": f"{stand_in}/data/data/gitea.db",
        "live": {"data": str(host.volume), "deployment": str(host.deployment)},
        "running": True,
        "image": "example.invalid/app:1.2.3",
        "image_id": IMAGE_ID,
    }
    (call,) = [call for call in host.calls("docker") if call.startswith("run ")]
    assert call == (
        "run --rm --network=none --cap-drop=ALL --security-opt=no-new-privileges:true --user=1000:1000 "
        f"--volume={stand_in}/data:/srv/example --env=EXAMPLE_A=1 --env=EXAMPLE_B=2 --entrypoint=example {IMAGE_ID} "
        "check --all"
    )
    code, said = role(host, "proof")
    assert code == 0 and "changed=0" in said and len(host.names()) == 2, said


@installed
def test_the_stand_in_goes_when_the_apps_own_proof_fails(host: Host) -> None:
    proof = [{INCLUDE: {"name": "standin.test.example", "tasks_from": "backup_accept"}}]
    for number, fault in enumerate(({"wanted": "other"}, {}), 1):
        host.hook(**({} if fault else {"docker_16": "exit 1"}))  # the second time the image refuses its work
        (host.top / "restored.json").unlink(missing_ok=True)
        code, said = host.play(proof, **fault)
        assert code != 0 and "own proof passed" not in said, said
        assert (host.top / "restored.json").exists()  # the proof was reached
        assert host.calls("docker")[-1].startswith("run --rm --network=none")
        names = host.names()
        assert len(names) == number and not names[0].startswith("."), "the stand-in holds the app's secrets"


def test_the_image_gets_its_input(host: Host) -> None:
    given = {"image": "example.invalid/tool:1", "user": "7:7", "volume": f"{host.volume}:/data:ro"}
    script = 'read -r line; echo "$line" > "$BACKUP_WORLD/heard"'
    code, said = role(
        host,
        "run_without_network",
        **{f"run_{k}": v for k, v in given.items()},
        run_command=["/bin/sh", "-c", script],
        run_stdin="/data/one\n/data/two",
    )
    assert code == 0, said
    (call,) = host.calls("docker")
    assert "--volume=" + given["volume"] + " --interactive --entrypoint=/bin/sh example.invalid/tool:1 -c " in call
    assert (host.top / "heard").read_text() == f"{host.volume}/one\n"


@installed
def test_the_proof_says_why_a_backup_failed(host: Host) -> None:
    host.hook(rsync_3="exit 1")
    code, said = role(host, "proof")
    assert code != 0 and "The backup of Example failed: rsync" in said
    assert host.runs and host.names() == []


@installed
def test_the_proof_is_about_the_backup_that_was_just_made(host: Host) -> None:
    """A folder dated in the future (a clock that was wrong) would otherwise be proven again and again."""
    (host.backups / backup_now(host)).rename(host.backups / "20990101T000000Z")
    code, said = role(host, "proof")
    assert code != 0 and "The newest backup in the folder is 20990101T000000Z" in said


@installed
def test_the_check_tells_that_the_nightly_backups_were_failing(host: Host) -> None:
    last = host.state / "last-run.json"
    last.write_text(json.dumps({"started": 1.0, "ok": False, "error": "nothing is mounted on /mnt/disk"}))
    code, said = role(host, "proof")
    assert code != 0 and "failed: nothing is mounted on /mnt/disk" in said
    assert len(host.names()) == 1
    record = json.loads(last.read_text())
    assert record["ok"] is True
    last.write_text(json.dumps({**record, "started": record["started"] - 50 * 3600}))
    code, said = role(host, "proof")
    assert code != 0 and "was 50.0 hours ago" in said


def test_the_proof_names_every_gap_until_it_is_settled(host: Host) -> None:
    """A link in the app's data; a helper's settings folder that was moved to a bigger disk, with a link left behind; and
    a credential file that is a link."""
    link, folder, file = host.volume / "leaves", host.helper, host.helper.parent / "credential"
    link.symlink_to(host.top / "other-disk")
    folder.rename(host.top / "bigger-disk")
    folder.symlink_to(host.top / "bigger-disk")
    (host.top / "secret-file").write_text("mine")
    file.symlink_to(host.top / "secret-file")
    paths = [str(folder), str(file)]
    code, said = role(host, "main", "proof", host_paths=paths)
    assert code != 0 and (
        f"does not hold what is behind these links: {file} -> {host.top}/secret-file; {folder} -> {host.top}/bigger-disk; "
        f"{link} -> {host.top}/other-disk." in said
    )
    assert "Three ways to settle it" in said and len(host.names()) == 1
    # Two are accepted; for the third the real folder is put back in the link's place.
    folder.unlink()
    (host.top / "bigger-disk").rename(folder)
    code, said = role(host, "main", "proof", host_paths=paths, accepted_links=[str(link), str(file)])
    assert code == 0, said


@installed
def test_a_failed_start_hands_over_to_the_unit_that_goes_on_trying(host: Host) -> None:
    """The run and its ExecStopPost cannot reach Docker; the unit named by OnFailure= can, a moment later."""
    config = host.top / "config/config.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "pause_seconds": 0}))
    # 1 to 4: up to the stop. Then every call fails: one after the stop, and two (stop, start) in each of the 5 tries
    # of the run and of ExecStopPost.
    host.hook(**{f"docker_{number}": "exit 1" for number in range(5, 26)})
    done = subprocess.run(
        [str(host.bin / "systemctl"), "start", "example-backup.service"], env=host.environment, check=False
    )
    assert done.returncode != 0
    assert host.runs and not (host.state / "stopped").exists() and len(host.calls("docker")) > 25


@pytest.mark.parametrize("state", ["absent", "teardown"])
@installed
def test_removal_keeps_every_backup(host: Host, state: str) -> None:
    backup_now(host)
    (host.top / "stamps").mkdir()
    (host.top / "stamps/stamp-example-backup.timer").touch()
    kept = tree(host.backups)
    code, said = role(host, state=state)
    assert code == 0, said
    assert host.files() == [] and not host.state.exists() and tree(host.backups) == kept and host.runs
    assert list((host.top / "stamps").iterdir()) == []
    units = json.loads((host.top / "systemd.json").read_text())
    assert not any(unit["active"] or unit["enabled"] for unit in units.values())
    if state == "absent":  # teardown is the same task file
        code, said = role(host, state=state)
        assert code == 0 and "changed=0" in said, said


@installed
def test_removal_starts_an_app_that_a_backup_left_stopped(host: Host) -> None:
    (host.state / "stopped").write_text("stopped")
    (host.top / "running").write_text("false")
    host.hook(**{f"docker_{number}": "exit 1" for number in range(1, 30)})
    config = host.top / "config/config.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "pause_seconds": 0}))
    code, said = role(host, state="absent")
    assert code != 0 and "IS STOPPED" in said and (host.state / "stopped").exists()
    assert "install/backup.py" in host.files(), "the program must stay while the app is down"
    # Nothing makes a new backup, and the unit that goes on trying is still on: also at the next boot.
    units = json.loads((host.top / "systemd.json").read_text())
    assert units["example-backup.timer"] == {"active": False, "enabled": False}
    assert units["example-backup-start-again.service"]["enabled"] is True
    host.hook()
    code, said = role(host, state="absent")
    assert code == 0 and host.runs and not host.state.exists(), said


def test_the_settings_are_documented() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    guide = (ROLE / "README.md").read_text("utf-8")
    specs = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text("utf-8"))["argument_specs"]
    assert set(specs) == {"main", "prove_restore", "run_without_network"}
    options = {name: option for spec in reversed(specs.values()) for name, option in spec["options"].items()}
    assert set(options) == set(defaults)
    for name, value in defaults.items():
        assert f"| `{name}` |" in guide, name
        assert options[name].get("required") or options[name]["default"] == value, name
