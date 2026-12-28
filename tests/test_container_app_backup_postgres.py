# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A PostgreSQL data folder as the app's database, and files a source never copies (backup.py, run for real)."""

import hashlib
import json
import runpy
from collections.abc import Iterator
from pathlib import Path

import pytest

from backup_standins import PROGRAM, Machine, machine


@pytest.fixture
def here(tmp_path: Path) -> Iterator[Machine]:
    yield from machine(tmp_path)


def settings(here: Machine) -> dict[str, object]:
    folder = here.volume / "db"
    (folder / "global").mkdir(parents=True)
    (folder / "PG_VERSION").write_text("17\n")
    (folder / "global/pg_control").write_text("control")
    (folder / "postmaster.pid").write_text("42")
    (here.volume / "secrets").mkdir()
    (here.volume / "secrets/master.key").write_text("key-that-stays-out")
    return {
        "sources": [{"name": "data", "path": str(here.volume), "exclude": ["secrets/master.key", "db/postmaster.pid"]}],
        "database": {"source": "data", "paths": ["db"], "engine": "postgres"},
    }


def test_the_folder_is_in_the_backup_and_the_named_files_are_not(here: Machine) -> None:
    changes = settings(here)
    assert here.run("prepare", **changes).returncode == 0
    for _ in range(2):
        done = here.run(**changes)
        assert done.returncode == 0, done.stderr
    name = json.loads(here.run("status", **changes).stdout)["backups"][-1]
    copy = here.backups / name / "data"
    assert (copy / "db/PG_VERSION").read_text() == "17\n" and (copy / "db/global/pg_control").is_file()
    assert not (copy / "secrets/master.key").exists() and not (copy / "db/postmaster.pid").exists()
    stand_in = here.run("stand-in", **changes)
    assert stand_in.returncode == 0, stand_in.stderr
    assert json.loads(stand_in.stdout)["database"].endswith("/data/db")


def test_a_folder_that_is_no_database_makes_no_backup(here: Machine) -> None:
    changes = settings(here)
    (here.volume / "db/global/pg_control").unlink()
    assert here.run("prepare", **changes).returncode == 0
    done = here.run(**changes)
    assert done.returncode != 0 and "no PostgreSQL data folder" in done.stderr
    assert not json.loads(here.run("status", **changes).stdout)["backups"]


def test_the_folder_counts_at_its_size_also_when_nothing_in_it_changed(tmp_path: Path) -> None:
    program = runpy.run_path(str(PROGRAM))
    folder = tmp_path / "data/db"
    folder.mkdir(parents=True)
    (folder / "big").write_bytes(b"x" * 3_000_000)
    config = {"database": {"source": "data", "paths": ["db"], "engine": "postgres"}}
    assert program["database_size"](config, tmp_path / "data") == 3_000_000


def test_pause_keeps_the_container_and_who_shares_its_network(here: Machine) -> None:
    changes = {**settings(here), "hold": "pause"}
    (here.top / "sharers").write_text("container:app-1 2026-01-01T10:00:01Z /sidecar\n")
    assert here.run("prepare", **changes).returncode == 0
    done = here.run(**changes)
    assert done.returncode == 0, done.stderr
    calls = (here.top / "calls.log").read_text()
    assert "compose pause" in calls and "compose unpause" in calls
    assert "compose stop" not in calls and "compose start" not in calls
    assert not (here.top / "paused").exists()


def test_a_container_that_is_not_joined_fails_the_run(here: Machine) -> None:
    changes = {**settings(here), "hold": "pause"}
    # Started before the app was: it sits in a network the app no longer has.
    (here.top / "sharers").write_text("container:app-1 2026-01-01T09:00:00Z /sidecar\n")
    assert here.run("prepare", **changes).returncode == 0
    done = here.run(**changes)
    assert done.returncode != 0 and "sidecar is not joined" in done.stderr
    assert len(json.loads(here.run("status", **changes).stdout)["backups"]) == 1
    assert not (here.top / "paused").exists()


def test_a_paused_app_that_a_killed_backup_left_is_let_go(here: Machine) -> None:
    changes = {**settings(here), "hold": "pause"}
    assert here.run("prepare", **changes).returncode == 0
    (here.top / "paused").write_text("")
    note = Path(str(json.loads(Path(here.config(**changes)).read_text())["state"])) / "stopped"
    note.write_text("stopped")
    done = here.run("start-again", **changes)
    assert done.returncode == 0 and not (here.top / "paused").exists() and not note.exists(), done.stderr


def test_an_app_that_somebody_else_paused_fails_the_run_and_stays_paused(here: Machine) -> None:
    changes = {**settings(here), "hold": "pause"}
    assert here.run("prepare", **changes).returncode == 0
    (here.top / "paused").write_text("")
    done = here.run(**changes)
    assert done.returncode != 0 and "is paused and no backup paused it" in done.stderr
    assert (here.top / "paused").exists() and "compose unpause" not in (here.top / "calls.log").read_text()
    assert not json.loads(here.run("status", **changes).stdout)["backups"]


def test_a_pause_that_was_cut_off_is_finished_before_the_app_is_let_go(here: Machine) -> None:
    changes = {**settings(here), "hold": "pause"}
    assert here.run("prepare", **changes).returncode == 0
    note = Path(str(json.loads(Path(here.config(**changes)).read_text())["state"])) / "stopped"
    note.write_text("stopping")  # Docker has not frozen it yet
    done = here.run("start-again", **changes)
    assert done.returncode == 0 and not note.exists(), done.stderr
    calls = (here.top / "calls.log").read_text()
    assert 0 <= calls.find("compose pause") < calls.find("compose unpause")
    assert not (here.top / "paused").exists()


def test_a_key_that_is_not_the_one_in_use_stops_before_anything(here: Machine) -> None:
    changes = settings(here)
    key = here.volume / "secrets/master.key"
    changes["expected_lines"] = [{"path": str(key), "sha256": hashlib.sha256(b"another").hexdigest()}]
    for action in ("check", "run"):
        done = here.run(action, **changes)
        assert done.returncode != 0 and "does not hold the value" in done.stderr
        assert "key-that-stays-out" not in done.stderr and "another" not in done.stderr
    assert not here.backups.exists() or not list(here.backups.glob("2*"))
    changes["expected_lines"][0]["sha256"] = hashlib.sha256(b"key-that-stays-out").hexdigest()
    assert here.run("prepare", **changes).returncode == 0
    assert here.run(**changes).returncode == 0
