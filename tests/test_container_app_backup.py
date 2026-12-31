# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The backup program (roles/container_app_backup/files/backup.py), run for real on a small machine in a temporary folder
(backup_standins.py): real rsync, real SQLite, real Git; docker is a stand-in."""

import ast
import fcntl
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backup_standins import IMAGE_ID, PROGRAM, SECRET, Machine, machine, tree


@pytest.fixture(scope="module")
def after_a_backup(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Machine]:
    top = tmp_path_factory.mktemp("backed-up") / "machine"
    top.mkdir()
    for made in machine(top):
        backup(made)
        made.keep()
        yield made


# Many tests begin with the same first backup of a new machine. They share it: with this mark, "here" is the machine as
# that backup left it, whatever the test before did. Not for a test that kills the backup: the program that the backup was
# waiting for goes on for some seconds, and would change the machine of the next test.
backed_up = pytest.mark.parametrize("here", ["backed-up"], indirect=True)


@pytest.fixture
def here(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Machine]:
    """A new machine; or the one of the mark "backed_up"."""
    if hasattr(request, "param"):
        shared = request.getfixturevalue("after_a_backup")
        shared.back()
        yield shared
        return
    yield from machine(tmp_path)


def first_backup(here: Machine) -> Path:
    (name,) = here.names()
    return here.backups / name


def backup(here: Machine, **changes: object) -> Path:
    """One backup that must work; its folder."""
    assert here.run("prepare", **changes).returncode == 0
    done = here.run(**changes)
    assert done.returncode == 0, done.stderr
    return here.backups / json.loads(here.run("status", **changes).stdout)["backups"][-1]


def rows(path: Path, table: str = "note") -> list[str]:
    connection = sqlite3.connect(path)
    try:
        assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        return [row[0] for row in connection.execute(f"SELECT * FROM {table}")]
    finally:
        connection.close()


def test_a_backup_holds_everything_as_it_was_when_the_app_stopped(here: Machine) -> None:
    here.sql("INSERT INTO note VALUES ('before the backup')")
    # The app's last changes come when it stops, after the first copy: a file with the same size and a database row.
    (here.top / "last-words.sh").write_text(
        f"sqlite3 {here.database} \"INSERT INTO note VALUES ('while stopping')\" 2>/dev/null || {sys.executable} -c "
        f"\"import sqlite3; c = sqlite3.connect('{here.database}'); "
        'c.execute(\\"INSERT INTO note VALUES (\'while stopping\')\\"); c.commit()"\n'
        f"printf 'name: EXAMPLE\\n' > {here.deployment}/compose.yml\n"
    )
    made = backup(here)
    assert tree(made / "data") == tree(here.volume)
    assert tree(made / "deployment") == tree(here.deployment)
    assert rows(made / "data/data/gitea.db") == ["before the backup", "while stopping"]
    assert (made / "deployment/compose.yml").read_text() == "name: EXAMPLE\n"
    assert tree(made / "host" / str(here.helper).lstrip("/")) == tree(here.helper)

    calls = here.calls("docker")
    stop, start = calls.index("compose stop --timeout=1 web"), calls.index("compose start web")
    assert stop < start and here.runs and not (here.state / "stopped").exists()
    record = json.loads((made / "backup.json").read_text())
    assert record["image"] == "example.invalid/app:1.2.3" and record["image_id"] == IMAGE_ID
    assert record["folders"] == {"data": str(here.volume), "deployment": str(here.deployment)}
    assert record["bytes"] >= 200_000 and record["stopped_seconds"] > 0


def test_only_root_can_open_a_backup_and_no_secret_is_printed(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    done = here.run()
    assert here.backups.stat().st_mode & 0o777 == 0o700
    assert all(path.stat().st_mode & 0o077 == 0 for path in here.backups.iterdir())
    stand_in = here.run("stand-in")
    for said in (done, stand_in, here.run("status")):
        assert said.returncode == 0 and SECRET not in said.stdout + said.stderr
    here.backups.chmod(0o755)
    refused = here.run()
    assert refused.returncode == 1 and "open to other accounts" in refused.stderr
    assert json.loads(here.run("prepare").stdout)["changed"] is True
    assert here.backups.stat().st_mode & 0o777 == 0o700


@backed_up
def test_unchanged_files_are_shared_and_an_older_backup_never_changes(here: Machine) -> None:
    first = first_backup(here)
    before = tree(first)
    here.sql("INSERT INTO note VALUES ('second day')")
    (here.volume / "packages/ab/new").write_text("new")
    # Only the mode changes, and only between the two copies: this must not reach the older backup through the file
    # that the first copy shares with it.
    (here.top / "last-words.sh").write_text(f"chmod 600 {here.volume}/custom/conf/app.ini\n")
    here.hook()
    second = backup(here)
    # While the app is stopped only what changed since the first copy is written, not what changed since the last day.
    assert "-first/data " in here.calls("rsync")[2] and "-first/deployment " in here.calls("rsync")[3]

    def inode(folder: Path, name: str) -> int:
        return (folder / "data" / name).stat().st_ino

    assert inode(first, "packages/ab/blob") == inode(second, "packages/ab/blob") != inode(here.volume, "..")
    assert (here.volume / "packages/ab/blob").stat().st_ino != inode(second, "packages/ab/blob")
    assert inode(first, "custom/conf/app.ini") != inode(second, "custom/conf/app.ini")
    assert inode(first, "data/gitea.db") != inode(second, "data/gitea.db")
    assert tree(first) == before
    assert rows(second / "data/data/gitea.db") == ["second day"] and rows(first / "data/data/gitea.db") == []
    record = json.loads((second / "backup.json").read_text())
    assert record["new_bytes"] < 100_000 < record["bytes"]
    helper = Path("host", str(here.helper).lstrip("/"), "password")
    assert (first / helper).stat().st_ino == (second / helper).stat().st_ino


def failed(here: Machine, done: subprocess.CompletedProcess, kept: list[str]) -> str:
    """A run that failed: the app runs, nothing half made is left, the older backups are there, and it says why."""
    assert done.returncode == 1 and done.stderr.startswith("Example backup: ")
    assert here.runs and not (here.state / "stopped").exists()
    assert here.names() == kept
    last = json.loads(here.run("status").stdout)["last_run"]
    assert last["ok"] is False and last["error"]
    return done.stderr


# Two folders of the app and one of its helpers: copies 1 and 2 while it runs, 3 and 4 while it is stopped, 5 after.
@pytest.mark.parametrize("number", [1, 2, 3, 4, 5])
@backed_up
def test_the_app_runs_again_when_any_copy_fails(here: Machine, number: int) -> None:
    good = first_backup(here)
    here.hook(**{f"rsync_{number}": "exit 1"})
    error = failed(here, here.run(), [good.name])
    assert "rsync" in error
    stopped = any(call.startswith("compose stop") for call in here.calls("docker"))
    assert stopped == (number >= 3)
    here.hook()
    assert len(json.loads(here.run("status").stdout)["backups"]) == 1
    backup(here)
    assert len(here.names()) == 2


@pytest.mark.parametrize("number", range(1, 14))
@backed_up
def test_the_app_runs_again_when_any_docker_call_fails_once(here: Machine, number: int) -> None:
    good = first_backup(here)
    here.hook(**{f"docker_{number}": "exit 1"})
    done = here.run()
    assert here.runs and not (here.state / "stopped").exists()
    assert good.name in here.names() and not [name for name in here.names() if name.startswith(".")]
    if done.returncode:
        failed(here, done, [good.name])


def test_a_backup_that_cannot_start_the_app_says_so_and_the_next_step_starts_it(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    # From the stop on every docker call fails, as with a Docker service that went away.
    here.hook(**{f"docker_{number}": "exit 1" for number in range(6, 40)})
    done = here.run()
    assert done.returncode == 1 and "EXAMPLE IS STOPPED and could not be started again" in done.stderr
    assert not here.runs and (here.state / "stopped").exists() and here.names() == []
    here.hook()
    again = here.run("start-again")
    assert again.returncode == 0 and "started again" in again.stdout
    assert here.runs and not (here.state / "stopped").exists()
    here.hook()
    assert here.run("start-again").returncode == 0 and here.calls("docker") == []


def cut_off(here: Machine, number: signal.Signals, step: str) -> int:
    """Send a signal to the backup while it is at a step, as systemd or a crash would. Returns its exit code."""
    here.hook(**{step: f"echo now > {here.top}/reached; sleep 8"})
    backup_run = subprocess.Popen(
        [sys.executable, "-I", str(PROGRAM), "run", str(here.config())],
        env=here.environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    until = time.monotonic() + 30
    while not (here.top / "reached").exists() and time.monotonic() < until:
        time.sleep(0.05)
    assert (here.top / "reached").exists()
    here.hook()
    backup_run.send_signal(number)
    backup_run.communicate(timeout=60)
    return backup_run.returncode


@backed_up
def test_a_backup_that_is_told_to_end_starts_the_app_first(here: Machine) -> None:
    good = first_backup(here)
    assert cut_off(here, signal.SIGTERM, "rsync_3") == 1
    assert here.runs and not (here.state / "stopped").exists() and here.names() == [good.name]
    assert "SIGTERM" in json.loads(here.run("status").stdout)["last_run"]["error"]


def test_a_killed_backup_leaves_a_note_and_the_app_is_started_from_it(here: Machine) -> None:
    good = backup(here)
    assert cut_off(here, signal.SIGKILL, "rsync_3") == -signal.SIGKILL
    # What systemd's ExecStopPost and the unit at boot find: a stopped app and the note.
    assert not here.runs and (here.state / "stopped").read_text() == "stopped"
    last = json.loads(here.run("status").stdout)["last_run"]
    assert last["ok"] is False and "cut off" in last["error"]
    assert json.loads(here.run("status").stdout)["backups"] == [good.name]
    assert here.run("start-again").returncode == 0
    assert here.runs and not (here.state / "stopped").exists()
    # The next backup clears what the killed one left.
    backup(here)
    assert len(here.names()) == 2 and not [name for name in here.names() if name.startswith(".")]


def test_a_stop_that_was_cut_off_is_finished_before_the_start(here: Machine) -> None:
    """Docker may still be stopping the app then; a start would do nothing and the app would go down after it."""
    backup(here)
    assert cut_off(here, signal.SIGKILL, "docker_4") == -signal.SIGKILL
    assert (here.state / "stopped").read_text() == "stopping" and here.runs
    assert here.run("start-again").returncode == 0
    assert [call for call in here.calls("docker") if call.startswith("compose st")] == [
        "compose stop --timeout=1 web",
        "compose start web",
    ]
    assert here.runs and not (here.state / "stopped").exists()


def test_the_next_backup_starts_an_app_that_was_left_stopped(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    (here.top / "running").write_text("false")
    (here.state / "stopped").write_text("stopped")
    done = here.run()
    assert done.returncode == 0 and "still stopped by an earlier backup" in done.stdout and here.runs


def test_an_app_that_was_not_running_is_copied_and_left_stopped(here: Machine) -> None:
    (here.top / "running").write_text("false")
    made = backup(here)
    assert tree(made / "data") == tree(here.volume)
    assert not here.runs and not any("compose st" in call for call in here.calls("docker"))


@backed_up
def test_a_copy_during_which_the_app_was_started_does_not_count(here: Machine) -> None:
    good = first_backup(here)
    here.hook(rsync_3=f"printf true > {here.top}/running")
    assert "started by something else" in failed(here, here.run(), [good.name])


def test_an_app_that_does_not_answer_fails_the_run_but_the_backup_is_kept(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    done = here.run(answers="http://127.0.0.1:9/", answer_seconds=0)
    assert done.returncode == 1 and "does not answer" in done.stderr
    assert len(here.names()) == 1 and rows(here.backups / here.names()[0] / "data/data/gitea.db") == []


def test_nothing_is_written_when_the_backup_disk_is_not_mounted(here: Machine) -> None:
    disk = here.backups.parent
    disk.mkdir()
    for action in ("prepare", "run"):
        done = here.run(action, mount_point=str(disk))
        assert done.returncode == 1 and f"nothing is mounted on {disk}" in done.stderr
    assert list(disk.iterdir()) == [] and here.runs and here.calls("docker") == []
    # The same settings with a real mount point: "/" always is one.
    backup(here, mount_point="/")
    other = here.run(mount_point="/proc")
    assert other.returncode == 1 and "is not on the disk mounted on /proc" in other.stderr


@backed_up
def test_too_little_room_stops_before_the_app_is_touched(here: Machine) -> None:
    good = first_backup(here)
    here.hook()
    error = failed(here, here.run(min_free_gib=10**6), [good.name])
    assert "too little room" in error and "1000000 GiB must stay free" in error
    assert here.calls("rsync") == [] and not any("compose stop" in call for call in here.calls("docker"))


def test_a_copy_that_would_not_leave_enough_room_is_not_started(here: Machine) -> None:
    """There is enough room now, but not after this copy (the first full one is the big one)."""
    disk = os.statvfs(here.top)
    free = disk.f_bavail * disk.f_frsize // 1024**3
    if free < 3:
        pytest.skip("the disk of this test has less than 3 GiB free")
    with (here.volume / "packages/ab/large").open("wb") as large:
        large.truncate(3 * 1024**3)  # a hole: takes no room here, but would be 3 GiB in a copy
    assert here.run("prepare").returncode == 0
    assert "too little room" in failed(here, here.run(min_free_gib=free - 1), [])
    assert here.calls("rsync") == []


def test_old_backups_go_and_the_newest_ones_always_stay(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    now = datetime.now(timezone.utc)  # noqa: UP017

    def fake(days: int) -> str:
        name = (now - timedelta(days=days)).strftime("%Y%m%dT%H%M%SZ")
        (here.backups / name / "data").mkdir(parents=True, mode=0o700)
        (here.backups / name / "backup.json").write_text("{}")
        return name

    ancient, older, old, recent = fake(200), fake(90), fake(15), fake(13)
    (here.backups / "notes-of-a-person").mkdir(mode=0o700)
    here.hook(rsync_3="exit 1")
    # A failed run removes nothing, however old: these may be the only good ones.
    failed(here, here.run(), sorted([ancient, older, old, recent, "notes-of-a-person"]))
    here.hook()
    made = backup(here)
    # 15 days is too old, but it is one of the three newest: a host whose clock jumps ahead keeps those.
    assert here.names() == sorted([old, recent, made.name, "notes-of-a-person"])


@backed_up
def test_a_damaged_database_never_becomes_a_backup(here: Machine) -> None:
    good = first_backup(here)
    with here.database.open("r+b") as database:
        database.seek(4096)
        database.write(b"\xff" * 4096)
    assert "SQLite" in failed(here, here.run(), [good.name])
    here.database.write_bytes(b"not a database at all" * 100)
    assert "SQLite refuses" in failed(here, here.run(), [good.name])
    here.database.unlink()
    assert "expected one database" in failed(here, here.run(), [good.name])


def test_a_write_ahead_log_is_part_of_the_backup_and_the_check_leaves_it_alone(here: Machine) -> None:
    """An app that was killed leaves its last changes in the log beside the database."""
    writer = sqlite3.connect(here.database)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("INSERT INTO note VALUES ('only in the log')")
    writer.commit()
    made = backup(here)
    log = made / "data/data/gitea.db-wal"
    assert log.read_bytes() == here.database.with_name("gitea.db-wal").read_bytes() != b""
    writer.close()
    restored = json.loads(here.run("stand-in").stdout)
    assert rows(Path(restored["path"]) / "data/data/gitea.db") == ["only in the log"]
    assert log.exists()


def test_one_backup_at_a_time(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    here.hook(rsync_1=f"echo now > {here.top}/reached; sleep 3")
    first = subprocess.Popen([sys.executable, "-I", str(PROGRAM), "run", str(here.config())], env=here.environment)
    while not (here.top / "reached").exists():
        time.sleep(0.05)
    second = here.run()
    assert second.returncode == 1 and "another backup is running" in second.stderr
    # The proof waits for a backup that is being made, and then uses it.
    restored = here.run("stand-in")
    assert first.wait(timeout=30) == 0
    assert json.loads(restored.stdout)["name"] == here.names()[-1]


def test_the_backup_folder_and_what_is_copied_are_never_inside_each_other(here: Machine) -> None:
    inside = here.deployment / "backups"
    assert here.run("prepare", destination=str(inside)).returncode == 0
    done = here.run(destination=str(inside))
    assert done.returncode == 1 and "inside each other" in done.stderr and here.runs


def test_a_restored_copy_is_the_same_and_opening_it_leaves_the_backup_alone(here: Machine) -> None:
    here.sql("INSERT INTO note VALUES ('keep me')")
    made = backup(here)
    before = tree(made)
    done = here.run("stand-in")
    assert done.returncode == 0, done.stderr
    restored = json.loads(done.stdout)
    assert restored == {
        "name": made.name,
        "path": str(here.backups / ".stand-in"),
        "database": str(here.backups / ".stand-in/data/data/gitea.db"),
        "live": {"data": str(here.volume), "deployment": str(here.deployment)},
        "running": True,
        "image_id": IMAGE_ID,
        "image": "example.invalid/app:1.2.3",
    }
    stand_in = Path(restored["path"])
    assert tree(stand_in / "data") == tree(made / "data") == tree(here.volume)
    assert tree(stand_in / "deployment") == tree(here.deployment)
    assert rows(stand_in / "data/data/gitea.db") == ["keep me"]
    (stand_in / "data/packages/ab/blob").write_bytes(b"whatever the app does to it")
    (stand_in / "data/data/gitea.db").write_bytes(b"")
    assert tree(made) == before
    # Every restore is a fresh one.
    assert tree(Path(json.loads(here.run("stand-in").stdout)["path"]) / "data") == tree(here.volume)


@backed_up
def test_a_restored_file_that_differs_is_noticed(here: Machine) -> None:
    # Before the second copying call, the file that was just restored is changed (same size, same time).
    blob = here.backups / ".stand-in/data/packages/ab/blob"
    wrapper = here.bin / "rsync"
    wrapper.write_text(
        wrapper.read_text().replace(
            'real = os.environ["BACKUP_RSYNC"]',
            'real = os.environ["BACKUP_RSYNC"]\n'
            f"import pathlib\nblob = pathlib.Path({str(blob)!r})\n"
            'if "--checksum" in args and blob.exists():\n'
            "    state = blob.stat()\n"
            '    blob.write_bytes(b"x" * state.st_size)\n'
            "    os.utime(blob, ns=(state.st_atime_ns, state.st_mtime_ns))",
        )
    )
    done = here.run("stand-in")
    assert done.returncode == 1 and "the restored data differs from the backup" in done.stderr


def test_without_a_backup_there_is_nothing_to_restore(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    done = here.run("stand-in")
    assert done.returncode == 1 and "no finished backup" in done.stderr
    assert json.loads(here.run("status").stdout) == {
        "newest_backup_hours_old": None,
        "last_run_failed": None,
        "last_run": None,
        "hours_ago": None,
        "backups": [],
        "links_outside": [],
        "links_not_accepted": [],
    }


def test_wrong_words_are_refused(here: Machine) -> None:
    assert here.run("restore").returncode == 2
    missing = subprocess.run(
        [sys.executable, "-I", str(PROGRAM), "run", str(here.top / "nowhere")], capture_output=True, check=False
    )
    assert missing.returncode == 1


def test_the_program_runs_with_the_python_of_an_older_host() -> None:
    """The host's /usr/bin/python3 may be older than the tests' one (3.10 on Ubuntu 22.04)."""
    text = PROGRAM.read_text("utf-8")
    ast.parse(text, feature_version=(3, 9))
    assert "import UTC" not in text and "datetime.UTC" not in text and "strict=True" not in text


# --- The points of the independent review (2026-12-23) -------------------------------------------------------------


def linked(here: Machine) -> Path:
    """The app's data folder moved to another place, with a link left behind. Returns the live database."""
    other = here.top / "other-disk"
    here.database.parent.rename(other)
    here.database.parent.symlink_to(other)
    return other / here.database.name


def test_a_link_on_the_way_to_the_database_stops_the_run_and_the_live_database_stays(here: Machine) -> None:
    live = linked(here)
    before = live.read_bytes()
    assert here.run("prepare").returncode == 0
    assert "a link on the way to the database" in failed(here, here.run(), [])
    assert live.read_bytes() == before
    assert not any("compose stop" in call for call in here.calls("docker"))


def test_a_database_behind_a_link_in_the_copy_does_not_count(here: Machine) -> None:
    """The link appears while the app stops, after the first look: the copy would hold a link and no database."""
    folder = here.database.parent
    (here.top / "last-words.sh").write_text(
        f"mv {folder} {here.top}/other-disk; ln -s {here.top}/other-disk {folder}\n"
    )
    before = here.database.read_bytes()
    assert here.run("prepare").returncode == 0
    assert "expected one database in the copy, found 0" in failed(here, here.run(), [])
    assert (here.top / "other-disk" / here.database.name).read_bytes() == before


def test_the_database_is_always_copied_from_the_stopped_app(here: Machine) -> None:
    """A change that leaves size and time as they were would be missed when the first copy were trusted."""
    here.sql("INSERT INTO note VALUES ('aaaa')")
    (here.top / "last-words.sh").write_text(
        f"{sys.executable} -c \"import os; p = '{here.database}'; s = os.stat(p); d = open(p, 'rb').read(); "
        "open(p, 'wb').write(d.replace(b'aaaa', b'bbbb')); os.utime(p, ns=(s.st_atime_ns, s.st_mtime_ns))\"\n"
    )
    assert rows(backup(here) / "data/data/gitea.db") == ["bbbb"]


def unwritable(here: Machine) -> str:
    """A shell command after which nothing in the state folder can be written, as on a full or read-only disk."""
    return f"chmod 400 {here.state}/*; chmod 500 {here.state}"


def writable(here: Machine) -> None:
    here.state.chmod(0o700)
    for path in here.state.iterdir():
        path.chmod(0o600)


@backed_up
def test_the_app_is_started_when_its_note_cannot_be_written(here: Machine) -> None:
    # The first question to Docker after the stop fails, and from then on nothing can be written.
    here.hook(docker_5=f"{unwritable(here)}; exit 1")
    done = here.run()
    assert done.returncode == 1 and here.runs
    assert "compose start web" in here.calls("docker")
    writable(here)


@pytest.mark.parametrize("action", ["start-again", "run"])
@backed_up
def test_a_stopped_app_is_started_before_anything_is_written(here: Machine, action: str) -> None:
    (here.top / "running").write_text("false")
    (here.state / "stopped").write_text("stopping")
    subprocess.run(["sh", "-c", unwritable(here)], check=True)
    here.hook()
    here.run(action)
    assert here.runs
    writable(here)


@backed_up
def test_a_copy_that_hangs_does_not_keep_the_app_down(here: Machine) -> None:
    good = first_backup(here)
    here.hook(rsync_3="sleep 40")
    began = time.monotonic()
    assert "did not end within" in failed(here, here.run(longest_stop_seconds=2), [good.name])
    assert time.monotonic() - began < 20
    assert here.run(longest_stop_seconds=0).returncode == 1 and here.runs


@pytest.mark.parametrize("number", [4, 7, 9])
@backed_up
def test_a_docker_that_hangs_once_does_not_keep_the_app_down(here: Machine, number: int) -> None:
    here.hook(**{f"docker_{number}": "sleep 40"})
    began = time.monotonic()
    here.run(docker_seconds=2)
    assert here.runs and not (here.state / "stopped").exists() and time.monotonic() - began < 30


@backed_up
def test_files_with_only_another_mode_count_as_new(here: Machine) -> None:
    """rsync writes them again in full, but its own total leaves them out."""
    (here.volume / "packages/ab/blob").chmod(
        0o600 if (here.volume / "packages/ab/blob").stat().st_mode & 0o44 else 0o644
    )
    second = backup(here)
    assert json.loads((second / "backup.json").read_text())["new_bytes"] >= 200_000


def test_the_programs_own_state_is_not_in_the_backup(here: Machine) -> None:
    made = backup(here, host_paths=[str(here.top / "etc/hel*"), str(here.state)])
    assert (made / "host" / str(here.helper).lstrip("/") / "password").is_file()
    assert not (made / "host" / str(here.state).lstrip("/")).exists()


@backed_up
def test_two_apps_never_share_a_backup_folder(here: Machine) -> None:
    made = first_backup(here)
    for action in ("check", "prepare", "run", "stand-in"):
        done = here.run(action, app="Other")
        assert done.returncode == 1 and "holds the backups of Example: Other needs another folder" in done.stderr
    assert here.names() == [made.name]
    # Without the mark (backups that were copied to a new disk by hand) the records say whose they are.
    (here.backups / ".backups-of").unlink()
    assert "already holds other things" in here.run("prepare", app="Other").stderr
    assert json.loads(here.run("prepare").stdout)["changed"] is True


def test_a_folder_that_holds_other_things_is_not_taken_over(here: Machine) -> None:
    here.backups.mkdir(parents=True)
    here.backups.chmod(0o755)
    (here.backups / "somebody-elses-file").write_text("mine")
    for action in ("check", "prepare"):
        done = here.run(action)
        assert done.returncode == 1 and "already holds other things (somebody-elses-file)" in done.stderr
    assert here.backups.stat().st_mode & 0o777 == 0o755 and here.names() == ["somebody-elses-file"]
    assert "was not prepared" in here.run(mount_point="").stderr or here.run().returncode == 1


def test_an_empty_folder_that_somebody_else_made_is_taken_over(here: Machine) -> None:
    above = here.backups.parent
    here.backups.mkdir(parents=True)
    here.backups.chmod(0o2775)
    above.chmod(0o775)
    here.foreign(here.backups, above)
    group = here.backups.stat().st_gid
    assert here.run("check").returncode == 0
    assert here.backups.stat().st_mode & 0o7777 == 0o2775 and list(here.backups.iterdir()) == []
    done = here.run("prepare")
    assert done.returncode == 0 and json.loads(done.stdout)["changed"] is True, done.stderr
    # The folder is not foreign any more, the one above still is, and that one was not touched.
    assert json.loads((here.top / "foreign.json").read_text()) == [above.stat().st_ino]
    assert (here.backups.stat().st_mode & 0o7777, above.stat().st_mode & 0o7777) == (0o700, 0o775)
    assert here.backups.stat().st_gid == group == os.getegid()
    assert (here.backups / ".backups-of").read_text() == "Example\n"
    assert json.loads(here.run("prepare").stdout)["changed"] is False
    backup(here)


def test_a_folder_of_somebody_else_with_something_in_it_is_refused(here: Machine) -> None:
    here.backups.mkdir(parents=True)
    here.backups.chmod(0o755)
    for name in ("d", "c", "b", ".a"):
        (here.backups / name).write_text("mine")
    here.foreign(here.backups)
    before = tree(here.backups)
    for action in ("check", "prepare"):
        done = here.run(action)
        assert (
            done.returncode == 1
            and (
                f"{here.backups} belongs to the account number 4242 and is not empty (.a, b, c). Backups of Example need a "
                "folder of their own that is empty or not there yet: move those things to another place, or name another"
            )
            in done.stderr
        )
    assert tree(here.backups) == before and here.backups.stat().st_mode & 0o777 == 0o755


def test_a_link_is_never_the_backup_folder(here: Machine) -> None:
    (here.top / "elsewhere").mkdir()
    here.backups.parent.mkdir()
    here.backups.symlink_to(here.top / "elsewhere")
    here.foreign(here.top / "elsewhere")
    for action in ("check", "prepare", "run"):
        assert here.run(action).returncode == 1
    assert "is a link or a file, not a folder" in here.run("check").stderr
    assert list((here.top / "elsewhere").iterdir()) == []


@pytest.mark.parametrize("instead", ["nothing", "an empty folder", "a copy with the mark", "a link"])
@backed_up
def test_a_run_fails_when_the_folder_above_is_used_to_put_another_in_its_place(here: Machine, instead: str) -> None:
    """The account that owns the folder above can do that also after the take-over."""
    good = first_backup(here)
    aside = here.backups.rename(here.backups.with_name("aside"))
    before = tree(aside)
    if instead == "a link":
        here.backups.symlink_to(aside)
    elif instead != "nothing":
        here.backups.mkdir(mode=0o700)
        if instead == "a copy with the mark":
            (here.backups / ".backups-of").write_text("Example\n")
        here.foreign(here.backups)
    now = here.names() if instead != "a link" else []
    asked = here.calls("docker")
    for action in ("run", "stand-in"):
        done = here.run(action)
        assert done.returncode == 1 and str(here.backups) in done.stderr, done.stderr
    assert json.loads((here.state / "last-run.json").read_text())["ok"] is False
    assert here.runs and here.calls("docker") == asked, "the app must not be touched"
    assert tree(aside) == before and (aside / good.name).is_dir()
    assert instead == "a link" or here.names() == now


def test_new_folders_above_the_backup_folder_stay_readable(here: Machine) -> None:
    deep = here.top / "disk/company/app"
    assert here.run("prepare", destination=str(deep)).returncode == 0
    assert deep.stat().st_mode & 0o777 == 0o700
    assert deep.parent.stat().st_mode & 0o777 == deep.parent.parent.stat().st_mode & 0o777 == 0o755


@pytest.mark.parametrize("code", [23, 24])
@backed_up
def test_files_that_move_under_rsync_are_allowed_only_while_the_app_runs(here: Machine, code: int) -> None:
    good = first_backup(here)
    here.hook(rsync_1=f"exit {code}")
    second = backup(here)
    assert tree(second / "data") == tree(here.volume)
    here.hook(rsync_3=f"exit {code}")
    assert f"ended with code {code}" in failed(here, here.run(), [good.name, second.name])


@pytest.mark.parametrize("containers", ["", "c0ffee c0ffee2"])
def test_none_or_several_containers_stop_the_run_before_the_app_is_touched(here: Machine, containers: str) -> None:
    assert here.run("prepare").returncode == 0
    (here.top / "containers").write_text("\n".join(containers.split()))
    found = len(containers.split())
    assert f"expected one web container in {here.deployment}, found {found}" in failed(here, here.run(), [])
    assert not any("compose stop" in call for call in here.calls("docker"))


def test_a_container_left_by_compose_run_is_not_the_app(here: Machine) -> None:
    (here.top / "containers").write_text("run-by-hand\nc0ffee\n")
    backup(here)


def test_an_app_that_does_not_stop_is_not_copied(here: Machine) -> None:
    assert here.run("prepare").returncode == 0
    (here.top / "stubborn").touch()
    assert "Example did not stop" in failed(here, here.run(), [])
    assert len(here.calls("rsync")) == 2  # the two copies while it ran


@backed_up
def test_a_stop_request_during_the_start_is_honoured_after_it(here: Machine) -> None:
    good = first_backup(here)
    assert cut_off(here, signal.SIGTERM, "docker_9") == 1
    assert here.runs and not (here.state / "stopped").exists() and here.names() == [good.name]
    assert "SIGTERM" in json.loads(here.run("status").stdout)["last_run"]["error"]


@backed_up
def test_starting_again_waits_its_turn_by_failing(here: Machine) -> None:
    """systemd tries the unit again after a failure; an answer of "done" would leave the app stopped."""
    (here.state / "stopped").write_text("stopped")
    (here.top / "running").write_text("false")
    holder = os.open(here.state, os.O_RDONLY)
    fcntl.flock(holder, fcntl.LOCK_EX)
    busy = here.run("start-again")
    assert busy.returncode == 1 and "another backup is running" in busy.stderr and not here.runs
    os.close(holder)
    assert here.run("start-again").returncode == 0 and here.runs


@backed_up
def test_a_forgotten_stand_in_is_removed_and_one_in_use_is_not(here: Machine) -> None:
    stand_in = Path(json.loads(here.run("stand-in").stdout)["path"])
    backup(here)
    assert stand_in.is_dir()
    os.utime(stand_in, (time.time() - 90_000,) * 2)
    backup(here)
    assert not stand_in.exists()


def test_a_link_that_leaves_what_is_copied_is_named_and_one_that_stays_is_not(here: Machine) -> None:
    other = here.top / "other-disk"
    other.mkdir()
    (here.volume / "stays").symlink_to("packages/ab")
    (here.volume / "to-another-source").symlink_to(here.deployment)
    (here.volume / "leaves").symlink_to(other)
    (here.volume / "packages/leaves too\n").symlink_to("../../other-disk/file")
    (here.helper / "helper-leaves").symlink_to(other)
    assert here.run("prepare").returncode == 0
    done = here.run()
    assert done.returncode == 0, done.stderr
    wanted = [
        {"path": str(here.helper / "helper-leaves"), "target": str(other)},
        {"path": str(here.volume / "leaves"), "target": str(other)},
        {"path": str(here.volume / "packages/leaves too\n"), "target": str(other / "file")},
    ]
    said = [line for line in done.stdout.splitlines() if line.startswith("NOT IN THE BACKUP: ")]
    assert said == [
        f"NOT IN THE BACKUP: the link {json.dumps(link['path'])} leads to {json.dumps(link['target'])}"
        for link in wanted
    ]
    (name,) = here.names()
    assert json.loads((here.backups / name / "backup.json").read_text())["links_outside"] == wanted
    accepted = [wanted[0]["path"], wanted[2]["path"], "/*", f"{here.volume}/leave?"]
    status = json.loads(here.run("status", accepted_links=accepted).stdout)
    # Letter for letter: a pattern accepts nothing.
    assert status["links_outside"] == wanted and status["links_not_accepted"] == [wanted[1]]


@pytest.mark.parametrize("name", [".unfinished-20260101T000000Z", ".stand-in"])
@backed_up
def test_a_link_in_the_place_of_a_leftover_is_refused_in_plain_words(here: Machine, name: str) -> None:
    good = first_backup(here)
    other = here.top / "other-disk"
    other.mkdir()
    (other / "precious").write_text("mine")
    (here.backups / name).symlink_to(other)
    done = here.run("stand-in" if name == ".stand-in" else "run")
    assert done.returncode == 1 and len(done.stderr.splitlines()) == 1
    assert f"{here.backups / name} is not a folder made by this program" in done.stderr
    assert (other / "precious").read_text() == "mine" and here.runs and here.names() == sorted([name, good.name])


@backed_up
def test_a_link_with_the_name_of_a_backup_is_not_a_backup(here: Machine) -> None:
    good = first_backup(here)
    (here.backups / "20200101T000000Z").symlink_to(good)
    assert json.loads(here.run("status").stdout)["backups"] == [good.name]


# --- The points of the second review (2026-12-23) -----------------------------------------------------------------


@pytest.mark.parametrize("what", ["folder", "file"])
def test_a_host_path_that_is_itself_a_link_is_named(here: Machine, what: str) -> None:
    """A helper's folder that was moved to a bigger disk, or its credential file: rsync copies the link, not what is in
    it, so the password is not in the backup."""
    moved = here.helper if what == "folder" else here.helper / "password"
    other = here.top / "bigger-disk"
    moved.rename(other)
    moved.symlink_to(other)
    paths = [str(here.top / "etc/hel*") if what == "folder" else str(moved)]
    assert here.run("prepare").returncode == 0
    done = here.run(host_paths=paths)
    assert done.returncode == 0, done.stderr
    gap = {"path": str(moved), "target": str(other)}
    assert f"NOT IN THE BACKUP: the link {json.dumps(str(moved))} leads to {json.dumps(str(other))}" in done.stdout
    status = json.loads(here.run("status", host_paths=paths).stdout)
    assert status["links_outside"] == status["links_not_accepted"] == [gap]
    # It is no gap when the target is copied as well.
    again = here.run(host_paths=[*paths, str(other)])
    assert again.returncode == 0 and "NOT IN THE BACKUP" not in again.stdout


@pytest.mark.parametrize(("action", "note"), [("start-again", b"\xff\xfe\x00"), ("run", b"\xff\xfe\x00"), ("run", b"")])
@backed_up
def test_a_damaged_note_does_not_keep_the_app_down(here: Machine, action: str, note: bytes) -> None:
    (here.top / "running").write_text("false")
    (here.state / "stopped").write_bytes(note)
    here.hook()
    done = here.run(action)
    assert done.returncode == 0, done.stderr
    assert here.runs and not (here.state / "stopped").exists()
    # What it says cannot be trusted, so the stop is finished first.
    assert here.calls("docker")[0] == "compose stop --timeout=1 web"


def test_status_says_how_old_the_newest_backup_is_and_whether_the_last_run_failed(here: Machine) -> None:
    made = backup(here)  # of this moment, so not the shared one
    good = json.loads(here.run("status").stdout)
    assert good["newest_backup_hours_old"] == 0.0 and good["last_run_failed"] is False
    earlier = (datetime.now(timezone.utc) - timedelta(hours=50)).strftime("%Y%m%dT%H%M%SZ")  # noqa: UP017
    made.rename(made.with_name(earlier))
    here.hook(rsync_1="exit 1")
    assert here.run().returncode == 1
    bad = json.loads(here.run("status").stdout)
    # The last run was a moment ago; the last backup was not.
    assert bad["newest_backup_hours_old"] == 50.0 and bad["last_run_failed"] is True and bad["hours_ago"] == 0.0


def test_numbers_written_as_text_are_numbers(here: Machine) -> None:
    """As some versions of Ansible write the settings file."""
    names = ("keep_days", "min_free_gib", "stop_seconds", "longest_stop_seconds", "docker_seconds", "answer_seconds")
    text = {name: str(here.settings[name]) for name in (*names, "pause_seconds")}
    made = backup(here, **text)
    assert "compose stop --timeout=1 web" in here.calls("docker")
    assert json.loads(here.run("stand-in", **text).stdout)["name"] == made.name


@backed_up
def test_a_docker_that_hangs_before_the_stop_ends_the_run(here: Machine) -> None:
    good = first_backup(here)
    here.hook(docker_1="sleep 40")
    began = time.monotonic()
    assert "docker volume inspect did not end within 2 seconds" in failed(here, here.run(docker_seconds=2), [good.name])
    assert time.monotonic() - began < 20


def run_changed(here: Machine, action: str, line: str, instead: str) -> subprocess.CompletedProcess:
    """The program with one line changed, for what a test cannot wait for or cannot make on this disk."""
    program = PROGRAM.read_text("utf-8")
    assert program.count(line) == 1
    (here.top / "changed.py").write_text(program.replace(line, instead))
    return subprocess.run(
        [sys.executable, "-I", str(here.top / "changed.py"), action, str(here.config())],
        env=here.environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


@backed_up
def test_the_room_for_the_check_of_the_database_is_counted(here: Machine) -> None:
    """SQLite checks a second copy of the database, on the backup disk too: a run that has no room for it must stop
    before the app is touched, and a restore before it copies anything."""
    good = first_backup(here)
    with sqlite3.connect(here.database) as database:
        database.execute("CREATE TABLE large (content BLOB)")
        database.execute("INSERT INTO large VALUES (zeroblob(400000000))")
    # Enough is free for one copy of the database, not for two.
    little = ("free = shutil.disk_usage(folder).free", "free = 600_000_000")
    here.hook()
    assert "too little room" in failed(here, run_changed(here, "run", *little), [good.name])
    assert not any("compose stop" in call for call in here.calls("docker")) and here.calls("rsync") == []
    backup(here)
    here.hook()
    done = run_changed(here, "stand-in", *little)
    assert done.returncode == 1 and "too little room" in done.stderr and here.calls("rsync") == []


@backed_up
def test_a_backup_disk_that_never_finishes_writing_ends_the_run(here: Machine) -> None:
    good = first_backup(here)
    (here.bin / "sync").write_text("#!/bin/sh\nsleep 40\n")
    (here.bin / "sync").chmod(0o755)
    done = run_changed(here, "run", "SYNC_SECONDS = 3600", "SYNC_SECONDS = 1")
    assert "sync --file-system" in failed(here, done, [good.name]) and "did not end within 1 seconds" in done.stderr


@backed_up
def test_a_helpers_file_that_changes_while_it_is_copied_gets_one_more_try(here: Machine) -> None:
    first = first_backup(here)
    before = tree(first)
    password = here.helper / "password"
    # The try that fails has already linked the file to the one of the backup before; then only its mode changes.
    rsync, inside = here.environment["BACKUP_RSYNC"], f"host{here.helper.parent}"
    half = f'{rsync} -aHAX --link-dest={first}/{inside} {here.helper} "$(ls -d {here.backups}/.unf*Z)/{inside}/"'
    here.hook(rsync_5=f"{half}; chmod 640 {password}; exit 23")
    second = backup(here)
    assert len(here.calls("rsync")) == 6 and tree(first) == before
    assert (second / "host" / str(password).lstrip("/")).stat().st_mode & 0o777 == 0o640
    # Not for ever, and not for another fault.
    here.hook(rsync_5="exit 23", rsync_6="exit 23")
    assert "ended with code 23" in failed(here, here.run(), [first.name, second.name])
    here.hook(rsync_5="exit 12")
    assert "ended with code 12" in failed(here, here.run(), [first.name, second.name])
    assert len(here.calls("rsync")) == 5
