# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Full backup of one app that runs in Docker Compose: its data, its deployment folder and its settings on the host.

  backup.py check CONFIG         refuse a backup disk or folder this app cannot have; changes nothing
  backup.py prepare CONFIG       the same check, then make the destination folder (root only)
  backup.py run CONFIG           make one backup (the daily unit runs this)
  backup.py start-again CONFIG   start the app if a backup stopped it and did not start it again
  backup.py status CONFIG        the last run and the finished backups
  backup.py stand-in CONFIG      restore the newest backup into DESTINATION/.stand-in and check it

CONFIG is the file that the Ansible role cookscodeinc.utils.container_app_backup writes; nothing here knows one app.
The role calls check before it writes anything, so there CONFIG may also be the settings themselves, as JSON.

A copy taken while the app writes can be inconsistent, so there are two: the first while the app runs, the second,
which only has to copy what changed since, while it is stopped. The app is started again whatever happens. A backup
is a full folder named for its time (UTC); a file that did not change is a hard link to the one in the backup before.
It gets its name only when it is complete and SQLite has checked the database. Messages hold paths and sizes only.
"""

from __future__ import annotations

import contextlib
import fcntl
import glob
import hashlib
import http.client
import json
import os
import pwd
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

GIB = 1024**3
UTC = timezone.utc  # noqa: UP017 - the host's Python may be older than 3.11
NAME = re.compile(r"\d{8}T\d{6}Z\Z")
NAME_FORMAT = "%Y%m%dT%H%M%SZ"
RECORD = "backup.json"
# Names the app a backup folder belongs to: two apps in one folder would remove each other's backups.
MARK = ".backups-of"
# So many of the newest backups always stay, whatever the clock of the host says.
KEEP_LEAST = 3
STAND_IN = ".stand-in"
# Folders of a run that did not finish, and old backups on their way out. The next run removes them.
LEFTOVERS = (".unfinished-", ".expired-")
# Times are compared to the nanosecond: whole seconds could miss a page written in the second of the first copy.
RSYNC = ("rsync", "-aHAX", "--numeric-ids", "--modify-window=-1")
# What SQLite may keep beside a database file.
BESIDE = ("", "-wal", "-journal", "-shm")
# The last word is "True" for a container that `docker compose run` made: not the app itself.
INSPECT = '{{.State.Running}} {{.Image}} {{.Config.Image}} {{index .Config.Labels "com.docker.compose.oneoff"}}'
# rsync's answers when files vanished (24) or changed (23) while it read them. Never allowed for the stopped app.
VANISHED, PARTIAL = 24, 23
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
# The settings that are numbers. Some versions of Ansible write them as text.
NUMBERS = (
    "keep_days",
    "min_free_gib",
    "stop_seconds",
    "longest_stop_seconds",
    "docker_seconds",
    "answer_seconds",
    "pause_seconds",
)
# How long the backup disk may take to write down what it still holds in memory.
SYNC_SECONDS = 3600


class BackupError(Exception):
    """This run made no backup; older backups are as they were."""


class BusyError(BackupError):
    """Another backup is being made."""


class ChangedError(BackupError):
    """Files changed while rsync read them (its code 23)."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise BackupError(message)


def explain(error: BaseException | None) -> str:
    """The error and what was going wrong before it, newest first."""
    parts: list[str] = []
    while error is not None:
        if str(error) and str(error) not in parts:
            parts.append(str(error))
        error = error.__context__
    return " | before that: ".join(parts) or "unknown error"


def end(process: subprocess.Popen[str]) -> None:
    """Kill a program and its children. One that hangs in the kernel (a stalled disk) is not waited for."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=10)


def command(
    *arguments: str, cwd: Path | None = None, allowed: tuple[int, ...] = (0,), seconds: float | None = None
) -> str:
    """Run a program and return what it said. After SECONDS it is killed and this fails."""
    try:
        process = subprocess.Popen(
            arguments,
            cwd=cwd,
            env={**os.environ, "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as error:
        raise BackupError(f"{arguments[0]} could not be run: {error}") from error
    try:
        said, complaint = process.communicate(timeout=seconds)
    except subprocess.TimeoutExpired as error:
        end(process)
        raise BackupError(f"{' '.join(arguments[:3])} did not end within {seconds:.0f} seconds") from error
    except BaseException:
        end(process)
        raise
    if process.returncode not in allowed:
        changed = arguments[0] == "rsync" and process.returncode == PARTIAL
        raise (ChangedError if changed else BackupError)(
            f"{' '.join(arguments[:3])} ended with code {process.returncode}: {complaint.strip()[-1500:]}"
        )
    return said


def remove(folder: Path) -> None:
    """Remove a folder this program made. Never through a link: that would be somebody else's data."""
    require(
        folder.is_dir() and not folder.is_symlink(),
        f"{folder} is not a folder made by this program (a link or a file is in its place). Look at it and remove it "
        "by hand; nothing was removed.",
    )
    shutil.rmtree(folder)


def size(number: float) -> str:
    return f"{number / GIB:.2f} GiB"


# --- The backup disk ---------------------------------------------------------------------------------------------


def mount_points() -> set[str]:
    """Every mount point of this machine (mountinfo writes a space as \\040)."""
    lines = Path("/proc/self/mountinfo").read_text("utf-8", "surrogateescape").splitlines()
    return {re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), line.split()[4]) for line in lines}


def require_disk(config: dict[str, Any]) -> None:
    """Without this a missing backup disk would mean writing into its empty mount folder, onto the system disk."""
    if not config["mount_point"]:
        return
    point = os.path.realpath(config["mount_point"])
    require(
        point in mount_points(),
        f"nothing is mounted on {point}: the backup disk is missing. Nothing was written.",
    )
    require(
        Path(os.path.realpath(config["destination"])).is_relative_to(point),
        f"{config['destination']} is not on the disk mounted on {point}. Nothing was written.",
    )


def strangers(config: dict[str, Any], folder: Path) -> list[str]:
    """What is in the folder besides finished backups of this app."""

    def ours(path: Path) -> bool:
        try:
            record = json.loads((path / RECORD).read_text("utf-8"))
        except (OSError, ValueError):
            return False
        return bool(NAME.fullmatch(path.name)) and record.get("app") == config["app"]

    return sorted(path.name for path in folder.iterdir() if not ours(path))


def require_lines(config: dict[str, Any]) -> None:
    """Files that hold what the settings say they hold, compared by the SHA-256 of a line: keys that are not in the backup
    and are kept elsewhere. No value is read into a message."""
    for wanted in config.get("expected_lines", []):
        path = Path(wanted["path"])
        lines = path.read_bytes().splitlines() if path.is_file() else []
        require(
            any(hashlib.sha256(line.strip()).hexdigest() == wanted["sha256"] for line in lines),
            f"{path} does not hold the value the settings give for it, so a backup could not be restored with them: "
            f"set the value this installation uses. Nothing was copied and {config['app']} was not touched",
        )


def check(config: dict[str, Any]) -> None:
    """The backup folder is not there yet, or empty (whoever made it), or holds this app's backups. Everything else is
    refused, and the message says what to do."""
    require_lines(config)
    require_disk(config)
    folder = Path(config["destination"])
    if not os.path.lexists(folder):
        return
    wanted = f"Backups of {config['app']} need a folder of their own that is empty or not there yet"
    require(folder.is_dir() and not folder.is_symlink(), f"{folder} is a link or a file, not a folder. {wanted}")
    owner = folder.stat().st_uid
    if owner != os.geteuid():
        inside = sorted(os.listdir(folder))
        require(
            not inside,
            f"{folder} belongs to the account {account(owner)} and is not empty ({', '.join(inside[:3])}). {wanted}: "
            "move those things to another place, or name another folder",
        )
        return
    if (folder / MARK).exists():
        require_own(config, folder)
        return
    others = strangers(config, folder)
    require(
        not others,
        f"{folder} already holds other things ({', '.join(others[:3])}). {wanted}, because it is closed to every "
        "other account: name another folder",
    )


def account(number: int) -> str:
    try:
        return pwd.getpwuid(number).pw_name
    except KeyError:
        return f"number {number}"


def take_over(folder: Path) -> None:
    """Make an empty folder of another account root's alone. It is held open meanwhile, and never through a link: its
    owner could put something else in its place at this moment."""
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchown(handle, os.geteuid(), os.getegid())
        os.fchmod(handle, 0o700)
        require(not os.listdir(handle), f"something was put into {folder} while it was taken over: look at it")
    finally:
        os.close(handle)


def prepare(config: dict[str, Any]) -> dict[str, Any]:
    """Make the backup folder, or take one that check() accepts. It becomes root's alone."""
    check(config)
    folder = Path(config["destination"])
    if not folder.exists():
        for parent in reversed([path for path in folder.parents if not path.exists()]):
            parent.mkdir()
            parent.chmod(0o755)
        folder.mkdir(mode=0o700)
    elif folder.stat().st_uid != os.geteuid():
        take_over(folder)
    mark = folder / MARK
    changed = not mark.exists()
    if changed:
        mark.write_text(config["app"] + "\n", "utf-8")
    if stat.S_IMODE(folder.stat().st_mode) != 0o700:
        folder.chmod(0o700)
        changed = True
    return {"changed": changed, "destination": str(folder)}


def require_own(config: dict[str, Any], folder: Path) -> None:
    mark = folder / MARK
    require(mark.is_file(), f"{folder} was not prepared for {config['app']}: run the role's backup entry point again")
    app = mark.read_text("utf-8").strip()
    require(app == config["app"], f"{folder} holds the backups of {app}: {config['app']} needs another folder")


def destination(config: dict[str, Any]) -> Path:
    require_disk(config)
    folder = Path(config["destination"])
    require(folder.is_dir() and not folder.is_symlink(), f"the backup folder {folder} is missing")
    state = folder.stat()
    require(
        state.st_uid == os.geteuid() and stat.S_IMODE(state.st_mode) & 0o077 == 0,
        f"{folder} is open to other accounts; a backup holds secrets, so the folder must be root's alone (0700)",
    )
    require_own(config, folder)
    return folder


def require_room(config: dict[str, Any], folder: Path, needed: int) -> None:
    free = shutil.disk_usage(folder).free
    require(
        free - needed >= config["min_free_gib"] * GIB,
        f"too little room on {folder}: {size(free)} free, this needs {size(needed)}, and "
        f"{config['min_free_gib']} GiB must stay free. Nothing was copied.",
    )


# --- Finished backups --------------------------------------------------------------------------------------------


def finished(folder: Path) -> list[str]:
    """Names of the finished backups, oldest first."""
    if not folder.is_dir():
        return []
    return sorted(
        p.name for p in folder.iterdir() if NAME.fullmatch(p.name) and not p.is_symlink() and (p / RECORD).is_file()
    )


def when(name: str) -> datetime:
    return datetime.strptime(name, NAME_FORMAT).replace(tzinfo=UTC)


def hours_since(moment: float) -> float:
    return round((time.time() - moment) / 3600, 1)


def clear_leftovers(folder: Path) -> None:
    for path in folder.iterdir():
        # A stand-in this old was left by a proof that was cut off; a younger one may be in use.
        forgotten = path.name == STAND_IN and time.time() - path.lstat().st_mtime > 24 * 3600
        if path.name.startswith(LEFTOVERS) or forgotten:
            remove(path)


def expire(config: dict[str, Any], folder: Path, newest: str) -> int:
    """Remove finished backups older than the days kept, never one of the newest. Returns how many are left."""
    oldest = when(newest) - timedelta(days=config["keep_days"])
    names = finished(folder)
    old = [name for name in names[:-KEEP_LEAST] if when(name) < oldest and name != newest]
    for name in old:
        # Renamed first: a half removed backup must never look like a finished one.
        remove((folder / name).rename(folder / f".expired-{name}"))
    return len(names) - len(old)


# --- What is copied ----------------------------------------------------------------------------------------------


def outside(folder: Path, path: Path) -> None:
    here, there = Path(os.path.realpath(folder)), Path(os.path.realpath(path))
    require(
        not here.is_relative_to(there) and not there.is_relative_to(here),
        f"the backup folder {folder} and {path} are inside each other",
    )


def app_sources(config: dict[str, Any], folder: Path) -> dict[str, Path]:
    """The folders the app writes: name in the backup -> path on this host (a Docker volume is looked up)."""
    found: dict[str, Path] = {}
    for source in config["sources"]:
        place = source.get("path") or command(
            *("docker", "volume", "inspect", "--format", "{{.Mountpoint}}", source["volume"]),
            seconds=config["docker_seconds"],
        )
        path = Path(place.strip())
        require(path.is_dir(), f"{path} ({source['name']} of {config['app']}) is not a folder")
        outside(folder, path)
        found[source["name"]] = path
    return found


def straight(folder: Path, path: str) -> bool:
    """No link on the way from FOLDER to PATH: rsync copies a link as a link, so what is behind it is not copied."""
    return os.path.realpath(folder / path) == os.path.join(os.path.realpath(folder), path)


def postgres(config: dict[str, Any]) -> bool:
    """A database that is a whole folder (PostgreSQL's data folder), not one SQLite file."""
    return config["database"].get("engine", "sqlite") == "postgres"


def left_out(config: dict[str, Any], part: str) -> list[str]:
    """rsync's options for the files of a source that are never copied (keys, for example)."""
    return [f"--exclude=/{path}" for source in config["sources"] if source["name"] == part for path in source.get("exclude", [])]


def require_database_inside(config: dict[str, Any], sources: dict[str, Path]) -> None:
    folder = sources[config["database"]["source"]]
    for path in config["database"]["paths"]:
        require(
            straight(folder, path),
            f"there is a link on the way to the database {folder / path}, so a backup would not hold it. "
            f"{config['app']} was not touched.",
        )


def database_size(config: dict[str, Any], folder: Path) -> int:
    """The room beside what rsync counts: SQLite's check reads a copy of its own (check_database). PostgreSQL's folder is
    copied whole every night, also where nothing in it changed, so it counts at its real size."""
    if postgres(config):
        files = (path for name in config["database"]["paths"] for path in (folder / name).rglob("*"))
        return sum(path.lstat().st_size for path in files if path.is_file() and not path.is_symlink())
    paths = [folder / f"{path}{side}" for path in config["database"]["paths"] for side in BESIDE]
    return sum(path.stat().st_size for path in paths if path.is_file())


def host_paths(config: dict[str, Any], folder: Path) -> list[Path]:
    """Settings and state of the app's helpers on this host, which are not written by the app itself. Not this
    program's own: its record of the last run would be copied in the middle of a run."""
    own = {os.path.realpath(path) for path in config["own"]}
    matches = {Path(match) for pattern in config["host_paths"] for match in glob.glob(pattern)}
    matches = {path for path in matches if os.path.realpath(path) not in own}
    kept = [path for path in sorted(matches) if not matches & set(path.parents)]
    for path in kept:
        outside(folder, path)
    return kept


def copy(
    source: str,
    target: Path,
    before: Path | None,
    *options: str,
    allowed: tuple[int, ...] = (0,),
    seconds: float | None = None,
) -> str:
    """rsync SOURCE into the new folder TARGET; files that are the same in BEFORE become hard links to it."""
    link = [f"--link-dest={before}"] if before is not None and before.is_dir() else []
    return command(*RSYNC, *options, *link, source, f"{target}/", allowed=allowed, seconds=seconds)


def copy_settings(path: Path, target: Path, before: Path | None, pause: int) -> None:
    """Copy one of the helpers' folders or files. Its own timer may write it at this moment: one more try then."""
    try:
        copy(str(path), target, before, allowed=(0, VANISHED))
    except ChangedError as error:
        print(f"{path} changed while it was copied, so it is copied once more ({error})")
        time.sleep(pause)
        # A new copy: rsync would change files of the backup before through the ones it shares with this half made one.
        half = target / path.name
        if half.is_dir() and not half.is_symlink():
            shutil.rmtree(half)
        else:
            half.unlink(missing_ok=True)
        copy(str(path), target, before, allowed=(0, VANISHED))


def measure(source: str, target: Path, before: Path | None, *options: str) -> tuple[int, int]:
    """Bytes in SOURCE, and how many of them a copy would write.

    Counted from rsync's list of changes, a line for each file that is not simply linked. Its own total leaves out
    files whose owner or mode changed and nothing else, and those are written again in full.
    """
    said = copy(
        source,
        target,
        before,
        "--dry-run",
        "--stats",
        "--no-human-readable",
        "--out-format=%i %l",
        *options,
        allowed=(0, PARTIAL, VANISHED),
    )
    total = re.search(r"^Total file size: ([0-9,]+)", said, re.MULTILINE)
    if total is None:
        raise BackupError(f"rsync did not say how much it would copy from {source}")
    written = re.findall(r"^[^h\s]f\S* (\d+)$", said, re.MULTILINE)
    return int(total[1].replace(",", "")), sum(int(number) for number in written)


def links_outside(copied: dict[Path, Path]) -> list[dict[str, str]]:
    """Every link whose target is in none of the copied places: what is behind it is not in the backup.

    COPIED: place on this host -> its copy. The copies are searched, because they do not change, and each link is
    followed from its place on the host. A place that is itself a link was copied as a link, so what it leads to does
    not count as copied.
    """
    places = [Path(os.path.realpath(place)) for place, copy_of_it in copied.items() if not copy_of_it.is_symlink()]
    found = []
    for place, copy_of_it in copied.items():
        links = [copy_of_it] if copy_of_it.is_symlink() else []
        for base, folders, files in os.walk(copy_of_it):
            links += [path for name in folders + files if (path := Path(base, name)).is_symlink()]
        for link in links:
            here = place / link.relative_to(copy_of_it)
            target = Path(os.path.realpath(here))
            if not any(target.is_relative_to(inside) for inside in places):
                found.append({"path": str(here), "target": str(target)})
    return sorted(found, key=lambda each: each["path"])


def database_files(config: dict[str, Any], copied: Path) -> Path:
    """The one database file in a copy (some versions of an app keep it in another folder)."""
    folder = copied / config["database"]["source"]
    paths = [path for path in config["database"]["paths"] if straight(folder, path)]
    there = Path.is_dir if postgres(config) else Path.is_file
    found = [folder / path for path in paths if there(folder / path)]
    require(len(found) == 1, f"expected one database in the copy, found {len(found)}")
    return found[0]


def check_database(config: dict[str, Any], folder: Path, copied: Path) -> None:
    """Let SQLite check a second copy of the copied database: opening the backup itself would change it."""
    source = database_files(config, copied)
    if postgres(config):
        # The app was stopped, so no process of the server is left and it recovers the copy as after a power cut. Only the
        # server itself could say more; here: the folder is a data folder and the copy of it is not empty.
        version, control = source / "PG_VERSION", source / "global/pg_control"
        require(
            version.is_file() and control.is_file() and version.stat().st_size > 0 and control.stat().st_size > 0,
            "the copied database folder has no PG_VERSION or global/pg_control: it is no PostgreSQL data folder",
        )
        return
    with tempfile.TemporaryDirectory(dir=folder, prefix=".unfinished-check-") as work:
        fresh = Path(work) / source.name
        shutil.copyfile(source, fresh)
        for side in ("-wal", "-journal"):
            extra = source.with_name(source.name + side)
            if extra.is_file():
                shutil.copyfile(extra, fresh.with_name(fresh.name + side))
        connection = sqlite3.connect(fresh)
        try:
            result = connection.execute("PRAGMA integrity_check(1)").fetchall()
            tables = connection.execute(
                "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = ?",
                (config["database"]["table"],),
            ).fetchone()
        except sqlite3.DatabaseError as error:
            raise BackupError(f"SQLite refuses the copy of the database: {error}") from error
        finally:
            connection.close()
    require(result == [("ok",)], "SQLite found errors in the copy of the database")
    require(tables == (1,), f"the copied database has no table {config['database']['table']}")


# --- The app -----------------------------------------------------------------------------------------------------


class App:
    """The app's one container. A note on disk says that a backup is stopping or has stopped it, until it runs again.

    With "hold": "pause" its processes are frozen instead: the container and its network stay, so containers that share
    that network stay joined to it. "Stopped" below then means paused."""

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.name = config["app"]
        self.note = Path(config["state"]) / "stopped"
        self.stopped_at = 0.0
        # From the stop until it answers again.
        self.stopped_seconds = 0.0
        self.pauses = config.get("hold", "stop") == "pause"

    def docker(self, *arguments: str, more_seconds: int = 0) -> str:
        """Ask Docker, with a time limit: a Docker that hangs must not keep the app down."""
        seconds = self.config["docker_seconds"] + more_seconds
        return command("docker", *arguments, cwd=Path(self.config["project"]), seconds=seconds)

    def container(self) -> dict[str, Any]:
        return self.find()[1]

    def find(self) -> tuple[str, dict[str, Any]]:
        """The app's container: its ID, and whether it runs and from which image."""
        service = self.config["service"]
        names = self.docker("compose", "ps", "--all", "--quiet", service).split()
        said = self.docker("container", "inspect", "--format", INSPECT, *names) if names else ""
        found = [words for words in map(str.split, said.splitlines()) if words[3:] != ["True"]]
        require(
            len(found) == 1,
            f"expected one {service} container in {self.config['project']}, found {len(found)}",
        )
        running, image_id, image = found[0][:3]
        identity = names[[line.split()[3:] != ["True"] for line in said.splitlines()].index(True)]
        return identity, {"running": running == "true", "image_id": image_id, "image": image}

    def state(self) -> dict[str, Any]:
        """Whether it is paused, when it was started, and its name."""
        said = self.docker(
            "container", "inspect", "--format", "{{.State.Paused}} {{.State.StartedAt}} {{.Name}}", self.find()[0]
        )
        paused, started, name = said.split()
        return {"paused": paused == "true", "started": started.rstrip("Z"), "name": name.lstrip("/")}

    def held(self) -> bool:
        """Whether it stands still: stopped, or paused."""
        return not self.container()["running"] or (self.pauses and self.state()["paused"])

    def sharers(self) -> dict[str, bool]:
        """The running containers that use its network: name -> started after it, so joined to the network it has now."""
        owner, state = self.find()[0], self.state()
        ids = self.docker("ps", "--quiet", "--no-trunc").split()
        form = "{{.HostConfig.NetworkMode}} {{.State.StartedAt}} {{.Name}}"
        said = self.docker("container", "inspect", "--format", form, *ids) if ids else ""
        return {
            name.lstrip("/"): started.rstrip("Z") >= state["started"]
            for mode, started, name in map(str.split, said.splitlines())
            if mode in (f"container:{owner}", f"container:{state['name']}")
        }

    def write_note(self, text: str) -> None:
        with self.note.open("w") as note:
            note.write(text)
            note.flush()
            os.fsync(note.fileno())

    def compose_stop(self) -> None:
        wait = self.config["stop_seconds"]
        self.docker("compose", "stop", f"--timeout={wait}", self.config["service"], more_seconds=wait)

    def stop(self) -> None:
        self.write_note("stopping")
        if self.pauses:
            self.docker("compose", "pause", self.config["service"])
        else:
            self.compose_stop()
        require(self.held(), f"{self.name} did not stop")
        self.write_note("stopped")

    def seconds_left(self) -> float | None:
        """How much longer this backup may keep the app stopped; no limit when it did not stop it."""
        if not self.stopped_at:
            return None
        longest = self.config["longest_stop_seconds"]
        left = self.stopped_at + longest - time.monotonic()
        require(left > 0, f"{self.name} may be stopped for at most {longest} seconds, and the copy is not finished")
        return left

    def start(self) -> None:
        """Start it and take the note away. A signal waits until this is done: it must not be left undone."""
        received: list[int] = []
        before = {number: signal.signal(number, lambda sent, _frame: received.append(sent)) for number in SIGNALS}
        try:
            self.start_now()
        finally:
            for number, handler in before.items():
                signal.signal(number, handler)
        if received:
            interrupted(received[0], None)

    def start_now(self) -> None:
        """Nothing that goes wrong here, a full or read-only system disk included, may keep it from the start."""
        problem = ""
        for attempt in range(5):
            if attempt:
                time.sleep(self.config["pause_seconds"])
            # A stop that was cut off may still be going on in Docker, and a start would do nothing then. A note that
            # cannot be read, or holds anything else, counts as cut off.
            cut_off = True
            with contextlib.suppress(Exception):
                cut_off = self.note.exists() and self.note.read_bytes() != b"stopped"
            if cut_off and not self.pauses:
                with contextlib.suppress(Exception):
                    self.compose_stop()
            try:
                if cut_off and self.pauses and self.container()["running"]:
                    self.finish_pause()
                if self.pauses and self.container()["running"]:
                    if self.state()["paused"]:
                        self.docker("compose", "unpause", self.config["service"])
                else:
                    self.docker("compose", "start", self.config["service"])
                if self.container()["running"] and not (self.pauses and self.state()["paused"]):
                    break
                problem = "its container does not run after the start"
            except Exception as error:
                problem = explain(error)
        else:
            raise BackupError(f"{self.name.upper()} IS STOPPED and could not be started again: {problem}")
        try:
            self.note.unlink(missing_ok=True)
        except OSError as error:
            # It runs. Failing here would make systemd try again, and that would stop it again.
            print(f"{self.name} runs, but the note {self.note} could not be removed: {error}", file=sys.stderr)

    def finish_pause(self) -> None:
        """A pause that was cut off may still be going on in Docker: ask again, until Docker has answered. Otherwise
        it could freeze the app after the note is gone."""
        try:
            self.docker("compose", "pause", self.config["service"])
        except Exception:
            if not self.state()["paused"]:
                raise

    def start_if_left_stopped(self) -> bool:
        if not self.note.exists():
            return False
        self.start()
        return True

    @contextlib.contextmanager
    def stopped(self) -> Iterator[None]:
        """The app does not run inside this block. It is started again afterwards, whatever happened."""
        # The note of an earlier backup was dealt with before: a pause found now is not this program's to end.
        require(
            not (self.pauses and self.container()["running"] and self.state()["paused"]),
            f"{self.name} is paused and no backup paused it: unpause it, then run the backup again",
        )
        if self.held():
            print(f"{self.name} was not running: copied as it is, and not started")
            yield
            require(self.held(), f"{self.name} was started during the copy")
            return
        self.stopped_at = time.monotonic()
        try:
            self.stop()
            yield
            require(self.held(), f"{self.name} was started by something else during the copy, so the copy does not count")
        finally:
            self.start()

    def answers(self) -> bool:
        """Wait until it answers after a start by this program; True at once when this program did not start it."""
        if not self.stopped_at:
            return True
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        until = time.monotonic() + self.config["answer_seconds"]
        while True:
            # Not listening yet, or another answer than a good one: ask again.
            quiet = contextlib.suppress(OSError, http.client.HTTPException)
            with quiet, opener.open(self.config["answers"], timeout=10):
                self.stopped_seconds = round(time.monotonic() - self.stopped_at, 1)
                return True
            if time.monotonic() >= until:
                self.stopped_seconds = round(time.monotonic() - self.stopped_at, 1)
                return False
            time.sleep(min(2, self.config["pause_seconds"]))


# --- One backup --------------------------------------------------------------------------------------------------


@contextlib.contextmanager
def lock(config: dict[str, Any], *, wait: bool) -> Iterator[None]:
    """One backup at a time. With wait, a backup that is being made is waited for. The lock is on the state folder
    itself: nothing is written, so a full or read-only disk cannot keep the app from being started."""
    handle = os.open(config["state"], os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError as error:
            raise BusyError("another backup is running") from error
        yield
    finally:
        os.close(handle)


def write_json(path: Path, content: dict[str, Any]) -> None:
    fresh = path.with_name(path.name + ".new")
    fresh.write_text(json.dumps(content, indent=1, sort_keys=True) + "\n")
    fresh.replace(path)


def make_backup(config: dict[str, Any], app: App) -> str:
    require_lines(config)
    folder = destination(config)
    clear_leftovers(folder)
    sources = app_sources(config, folder)
    require_database_inside(config, sources)
    helpers = host_paths(config, folder)
    names = finished(folder)
    before = folder / names[-1] if names else None
    while (name := datetime.now(UTC).strftime(NAME_FORMAT)) in names:
        time.sleep(0.2)
    began = datetime.now(UTC)
    work, first = folder / f".unfinished-{name}", folder / f".unfinished-{name}-first"

    def old(*parts: str) -> Path | None:
        return before.joinpath(*parts) if before else None

    try:
        for path in (work, first):
            path.mkdir(mode=0o700)
        sizes = [measure(f"{path}/", first / part, old(part), *left_out(config, part)) for part, path in sources.items()]
        for path in helpers:
            place = Path("host", *path.parent.parts[1:])
            (work / place).mkdir(parents=True, exist_ok=True)
            sizes.append(measure(str(path), work / place, old(*place.parts)))
        total, new = sum(both[0] for both in sizes), sum(both[1] for both in sizes)
        require_room(config, folder, new + database_size(config, sources[config["database"]["source"]]))

        # The database is left out here, so it is always copied while the app is stopped.
        sides = ("",) if postgres(config) else BESIDE
        database = [f"--exclude=/{path}{side}" for path in config["database"]["paths"] for side in sides]
        for part, path in sources.items():
            leave_out = left_out(config, part) + (database if part == config["database"]["source"] else [])
            copy(f"{path}/", first / part, old(part), *leave_out, allowed=(0, PARTIAL, VANISHED))
        shared = app.sharers() if app.pauses and not app.held() else {}
        with app.stopped():
            for part, path in sources.items():
                copy(f"{path}/", work / part, first / part, *left_out(config, part), seconds=app.seconds_left())
        answered = app.answers()
        for path in helpers:
            place = Path("host", *path.parent.parts[1:])
            copy_settings(path, work / place, old(*place.parts), config["pause_seconds"])

        check_database(config, folder, work)
        container = app.container()
        copied = {path: work / part for part, path in sources.items()}
        copied |= {path: work / "host" / path.relative_to("/") for path in helpers}
        links = links_outside(copied)
        for link in links:
            # As JSON: a name may hold any character, a line break too.
            print(f"NOT IN THE BACKUP: the link {json.dumps(link['path'])} leads to {json.dumps(link['target'])}")
        write_json(
            work / RECORD,
            {
                "app": app.name,
                "name": name,
                "started": began.isoformat(timespec="seconds"),
                "finished": datetime.now(UTC).isoformat(timespec="seconds"),
                "stopped_seconds": app.stopped_seconds,
                "image": container["image"],
                "image_id": container["image_id"],
                "bytes": total,
                "new_bytes": new,
                "folders": {part: str(path) for part, path in sources.items()},
                "host": [str(path) for path in helpers],
                "links_outside": links,
            },
        )
        shutil.rmtree(first)
        command("sync", "--file-system", str(folder), seconds=SYNC_SECONDS)
        work.rename(folder / name)
    finally:
        for path in (work, first):
            if path.exists():
                shutil.rmtree(path)
    left = expire(config, folder, name)
    print(
        f"{app.name} backup {folder / name}: {size(total)}, {size(new)} of it new; "
        f"{app.name} was down for {app.stopped_seconds} seconds; {left} backups kept"
    )
    if app.pauses and shared:
        now = app.sharers()
        apart = sorted(set(shared) - {other for other, joined in now.items() if joined})
        apart += sorted(other for other, joined in now.items() if not joined and other not in apart)
        require(
            not apart,
            f"the backup {name} is complete, but {', '.join(apart)} is not joined to the network of {app.name}: "
            "restart it",
        )
    require(
        answered,
        f"the backup {name} is complete, but {app.name} does not answer at {config['answers']} "
        f"{config['answer_seconds']} seconds after it was started again",
    )
    return name


def run(config: dict[str, Any]) -> None:
    last = Path(config["state"]) / "last-run.json"
    with lock(config, wait=False):
        outcome: dict[str, Any] = {
            "started": datetime.now(UTC).timestamp(),
            "ok": False,
            "error": "the run was cut off before it ended",
        }
        app = App(config)
        try:
            # Before the first write: that may fail, and the app must run again all the same.
            if app.start_if_left_stopped():
                print(f"{app.name} was still stopped by an earlier backup and was started again")
            write_json(last, outcome)
            outcome.update(ok=True, error="", name=make_backup(config, app))
        except (BackupError, OSError) as error:
            outcome["error"] = explain(error)
            raise
        finally:
            write_json(last, outcome)


def start_again(config: dict[str, Any]) -> None:
    """Fails while another backup or a proof holds the lock: systemd then tries again (Restart= in the unit)."""
    app = App(config)
    if not app.note.exists():
        return
    with lock(config, wait=False):
        if app.start_if_left_stopped():
            print(f"{app.name} was left stopped by a backup and was started again")


def status(config: dict[str, Any]) -> dict[str, Any]:
    """For people and for the proof. The age of the newest backup is the honest number: it grows whatever the reason is
    that none is made, also when the program is not even started."""
    last = Path(config["state"]) / "last-run.json"
    outcome = json.loads(last.read_text()) if last.is_file() else None
    folder = Path(config["destination"])
    names = finished(folder)
    links = json.loads((folder / names[-1] / RECORD).read_text()).get("links_outside", []) if names else []
    return {
        "newest_backup_hours_old": hours_since(when(names[-1]).timestamp()) if names else None,
        "last_run_failed": not outcome["ok"] if outcome else None,
        "last_run": outcome,
        "hours_ago": hours_since(outcome["started"]) if outcome else None,
        "backups": names,
        # Of the newest backup: what lies behind these links is not in it, and which of them nobody has accepted.
        "links_outside": links,
        "links_not_accepted": [link for link in links if link["path"] not in config["accepted_links"]],
    }


def stand_in(config: dict[str, Any]) -> dict[str, Any]:
    """Restore the app's folders of the newest backup, as the guide says, and compare every file by checksum."""
    with lock(config, wait=True):
        folder = destination(config)
        names = finished(folder)
        require(len(names) > 0, f"there is no finished backup in {folder}")
        backup, target = folder / names[-1], folder / STAND_IN
        if os.path.lexists(target):
            remove(target)
        target.mkdir(mode=0o700)
        parts = [source["name"] for source in config["sources"]]
        needed = sum(measure(f"{backup / part}/", target / part, None)[1] for part in parts)
        # No check copy is made of PostgreSQL's folder: the stand-in's copy of it is counted in NEEDED.
        extra = 0 if postgres(config) else database_size(config, backup / config["database"]["source"])
        require_room(config, folder, needed + extra)
        for part in parts:
            copy(f"{backup / part}/", target / part, None)
            differences = copy(
                f"{backup / part}/", target / part, None, "--dry-run", "--checksum", "--delete", "--itemize-changes"
            )
            require(not differences.strip(), f"the restored {part} differs from the backup {backup.name}")
        check_database(config, folder, target)
        return {
            "name": backup.name,
            "path": str(target),
            "database": str(database_files(config, target)),
            # Where each folder is on this host: the live data.
            "live": json.loads((backup / RECORD).read_text("utf-8"))["folders"],
            **App(config).container(),
        }


ACTIONS = {
    "check": check,
    "prepare": prepare,
    "run": run,
    "start-again": start_again,
    "status": status,
    "stand-in": stand_in,
}


def settings(given: str) -> dict[str, Any]:
    config = json.loads(given if given.startswith("{") else Path(given).read_text("utf-8"))
    return {**config, **{name: int(config[name]) for name in NUMBERS}}


def interrupted(number: int, _frame: Any) -> None:
    raise BackupError(f"it was interrupted ({signal.Signals(number).name})")


def main(arguments: list[str]) -> int:
    if len(arguments) != 2 or arguments[0] not in ACTIONS:
        print(f"usage: backup.py {'|'.join(ACTIONS)} CONFIG", file=sys.stderr)
        return 2
    os.umask(0o077)
    for number in SIGNALS:
        signal.signal(number, interrupted)
    app = "App"
    try:
        config = settings(arguments[1])
        app = config["app"]
        answer = ACTIONS[arguments[0]](config)
        if answer is not None:
            print(json.dumps(answer))
        return 0
    except (BackupError, OSError) as error:
        print(f"{app} backup: {explain(error)}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
