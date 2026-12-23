# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The role container_app_backup, run with real Ansible on the small machine of backup_standins.py.

The systemctl stand-in runs the installed unit's own commands, so what is tested is what the timer would run.
"""

import json
import os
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


@pytest.fixture
def host(tmp_path: Path) -> Iterator[Host]:
    made = Host(tmp_path)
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
    try:
        yield made
    finally:
        made.close()


def role(host: Host, *entry_points: str, check: bool = False, **changes: Any) -> tuple[int, str]:
    tasks = [{"ansible.builtin.include_role": {"name": NAME, "tasks_from": e}} for e in entry_points or ["main"]]
    code, said = host.play(tasks, check=check, **{f"container_app_backup_{k}": v for k, v in changes.items()})
    return code, " ".join(said.split())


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
    code, said = role(host, check=True)
    assert code == 0 and "changed=0" not in said, said
    assert host.files() == [] and not host.backups.exists()


def settings(unit: Path) -> list[str]:
    return [line for line in unit.read_text().splitlines() if line and not line.startswith("#")]


def test_the_units_go_on_trying_and_do_not_hide_a_missing_disk(host: Host) -> None:
    code, said = role(host)
    assert code == 0, said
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
    # Requires= would cancel the tries while Docker is down.
    assert "Wants=docker.service" in again and "Requires=docker.service" not in again


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="this machine has no systemd-analyze")
def test_systemd_accepts_the_units(host: Host) -> None:
    assert role(host)[0] == 0
    (host.units / "docker.service").write_text("[Service]\nExecStart=/bin/true\n")
    done = subprocess.run(
        ["systemd-analyze", "verify", *(str(host.units / Path(name).name) for name in INSTALLED[2:])],
        env={**os.environ, "SYSTEMD_UNIT_PATH": f"{host.units}:"},
        capture_output=True,
        text=True,
        check=False,
    )
    ours = [line for line in done.stderr.splitlines() if "example-backup" in line]
    assert ours == [], done.stderr


def test_the_run_waits_for_the_backup_disk(host: Host) -> None:
    """The unit names the mount point; the templates are rendered by the real role on a machine without that disk."""
    disk = host.backups.parent
    code, said = role(host, mount_point=str(disk))
    assert code != 0 and f"nothing is mounted on {disk}" in said
    assert not disk.exists() and not host.systemctl()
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


def test_a_backup_is_made_restored_and_proven(host: Host) -> None:
    show = {"ansible.builtin.debug": {"var": "container_app_backup_restored"}}
    include = "ansible.builtin.include_role"
    tasks = [{include: {"name": NAME}}, {include: {"name": NAME, "tasks_from": "restore_stand_in"}}, show]
    code, said = host.play(tasks)
    assert code == 0, said
    (stand_in, name) = host.names()
    assert stand_in == ".stand-in" and IMAGE_ID in said and name in said
    assert tree(host.backups / name / "data") == tree(host.volume) == tree(host.backups / ".stand-in/data")
    code, said = role(host, "remove_stand_in", "check_last_run")
    assert code != 0 and host.names() == [name]  # check_last_run belongs after restore_stand_in, in one play
    code, said = role(host, "restore_stand_in", "remove_stand_in", "check_last_run")
    assert code == 0 and len(host.names()) == 2, said


def test_the_proof_says_why_a_backup_failed(host: Host) -> None:
    assert role(host)[0] == 0
    host.hook(rsync_3="exit 1")
    code, said = role(host, "restore_stand_in")
    assert code != 0 and "The backup of Example failed: rsync" in said
    assert host.runs and host.names() == []


def test_the_proof_is_about_the_backup_that_was_just_made(host: Host) -> None:
    """A folder dated in the future (a clock that was wrong) would otherwise be proven again and again."""
    code, said = role(host, "main", "restore_stand_in")
    assert code == 0, said
    (_, name) = host.names()
    (host.backups / name).rename(host.backups / "20990101T000000Z")
    code, said = role(host, "restore_stand_in")
    assert code != 0 and "The newest backup in the folder is 20990101T000000Z" in said


def test_the_check_tells_that_the_nightly_backups_were_failing(host: Host) -> None:
    proof = ("restore_stand_in", "remove_stand_in", "check_last_run")
    assert role(host)[0] == 0
    last = host.state / "last-run.json"
    last.write_text(json.dumps({"started": 1.0, "ok": False, "error": "nothing is mounted on /mnt/disk"}))
    code, said = role(host, *proof)
    assert code != 0 and "failed: nothing is mounted on /mnt/disk" in said
    assert len(host.names()) == 1
    record = json.loads(last.read_text())
    assert record["ok"] is True
    last.write_text(json.dumps({**record, "started": record["started"] - 50 * 3600}))
    code, said = role(host, *proof)
    assert code != 0 and "was 50.0 hours ago" in said
    assert role(host, *proof)[0] == 0


def test_the_check_names_a_gap_until_it_is_accepted(host: Host) -> None:
    proof = ("main", "restore_stand_in", "remove_stand_in", "check_last_run")
    link = host.volume / "leaves"
    link.symlink_to(host.top / "other-disk")
    code, said = role(host, *proof)
    assert code != 0 and f"does not hold what is behind these links: {link} -> {host.top}/other-disk." in said
    assert "Add each target" in said and len(host.names()) == 1
    code, said = role(host, *proof, accepted_links=[str(link)])
    assert code == 0, said


def test_a_failed_start_hands_over_to_the_unit_that_goes_on_trying(host: Host) -> None:
    """The run and its ExecStopPost cannot reach Docker; the unit named by OnFailure= can, a moment later."""
    assert role(host)[0] == 0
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
def test_removal_keeps_every_backup(host: Host, state: str) -> None:
    assert role(host, "main", "restore_stand_in", "remove_stand_in")[0] == 0
    (host.top / "stamps").mkdir()
    (host.top / "stamps/stamp-example-backup.timer").touch()
    kept = tree(host.backups)
    code, said = role(host, state=state)
    assert code == 0, said
    assert host.files() == [] and not host.state.exists() and tree(host.backups) == kept and host.runs
    assert list((host.top / "stamps").iterdir()) == []
    units = json.loads((host.top / "systemd.json").read_text())
    assert not any(unit["active"] or unit["enabled"] for unit in units.values())
    code, said = role(host, state=state)
    assert code == 0 and "changed=0" in said, said


def test_removal_starts_an_app_that_a_backup_left_stopped(host: Host) -> None:
    assert role(host)[0] == 0
    (host.state / "stopped").write_text("stopped")
    (host.top / "running").write_text("false")
    host.hook(**{f"docker_{number}": "exit 1" for number in range(1, 30)})
    config = host.top / "config/config.json"
    config.write_text(json.dumps({**json.loads(config.read_text()), "pause_seconds": 0}))
    code, said = role(host, state="absent")
    assert code != 0 and "IS STOPPED" in said and (host.state / "stopped").exists()
    assert "install/backup.py" in host.files(), "the program must stay while the app is down"
    host.hook()
    code, said = role(host, state="absent")
    assert code == 0 and host.runs and not host.state.exists(), said


def test_the_settings_are_documented() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text("utf-8"))
    guide = (ROLE / "README.md").read_text("utf-8")
    options = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text("utf-8"))["argument_specs"]
    assert set(options) == {"main", "restore_stand_in", "remove_stand_in", "check_last_run"}
    assert set(options["main"]["options"]) == set(defaults)
    for name, value in defaults.items():
        assert f"| `{name}` |" in guide, name
        if "default" in options["main"]["options"][name]:
            assert options["main"]["options"][name]["default"] == value, name
