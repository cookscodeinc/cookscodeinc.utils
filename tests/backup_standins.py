# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A small machine for the backup tests: an app with a real SQLite file and real Git repositories in a temporary
folder, and stand-ins for docker, systemctl and sudo. rsync, git, SQLite and the backup program are the real ones.

Every docker and rsync call is counted. A test can put a shell command before any of them (HOOKS): to make that call
fail, to kill the backup, or to change something while the backup is at that step. Tests that start from the same
machine make it once: keep() remembers it, and back() makes it that machine again.
"""

import copy
import http.server
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "roles/container_app_backup/files/backup.py"
IMAGE_ID = "sha256:" + "ab" * 32
SECRET = "do-not-print-this-key"
# The first line of the stand-ins: they need nothing but Python itself, and start much faster this way. One backup
# starts more than twenty of them, so each imports only what every call needs.
PYTHON = f"#!{sys.executable} -IS\n"

COUNTED = r"""
import os, sys
world = os.environ["BACKUP_WORLD"]
def read(name):
    with open(os.path.join(world, name)) as file:
        return file.read()
def write(name, text, mode="w"):
    with open(os.path.join(world, name), mode) as file:
        file.write(text)
def step(kind, line):
    write("calls.log", kind + " " + line + "\n", "a")
    number = sum(1 for each in read("calls.log").splitlines() if each.startswith(kind + " "))
    if os.path.exists(os.path.join(world, "hooks", f"{kind} {number}")):
        import subprocess
        code = subprocess.run(["sh", "-c", read(f"hooks/{kind} {number}")], cwd=world).returncode
        if code:
            print(f"{kind} call {number} fails in this test", file=sys.stderr)
            sys.exit(code)
"""

DOCKER = (
    PYTHON
    + COUNTED
    + r"""
args = sys.argv[1:]
step("docker", " ".join(args))
if args[:2] == ["volume", "inspect"]:
    print(os.path.join(world, "volume"))
elif args[:2] == ["container", "inspect"] and "Paused" in args[3]:
    paused = os.path.exists(os.path.join(world, "paused"))
    print("true" if paused else "false", "2026-01-01T10:00:00.5Z", "/app-1")
elif args[:2] == ["container", "inspect"] and "NetworkMode" in args[3]:
    print(read("sharers"), end="")
elif args[:1] == ["ps"]:
    if os.path.exists(os.path.join(world, "sharers")):
        print("\\n".join(line.split()[2].strip("/") for line in read("sharers").splitlines()))
elif args[:2] == ["compose", "pause"]:
    write("paused", "")
elif args[:2] == ["compose", "unpause"]:
    os.remove(os.path.join(world, "paused"))
elif args[:2] == ["container", "inspect"]:
    for name in args[4:]:
        one_off = " True" if name.startswith("run") else " "
        print(read("running"), os.environ["BACKUP_IMAGE_ID"], read("image") + one_off)
elif args[:2] == ["compose", "ps"]:
    print(read("containers"))
elif args[:2] == ["compose", "stop"]:
    if read("running") == "true":
        # What an app does when it stops: it writes its last changes.
        last = os.path.join(world, "last-words.sh")
        if os.path.exists(last):
            import subprocess
            subprocess.run(["sh", last], cwd=world, check=True)
    if not os.path.exists(os.path.join(world, "stubborn")):
        write("running", "false")
elif args[:2] == ["compose", "start"]:
    write("running", "true")
elif args[:2] == ["compose", "up"]:
    # Makes the container again when the Compose file names another image, and starts it.
    named = [line.split()[1].strip(chr(34)) for line in open("compose.yml") if line.strip().startswith("image:")]
    if named:
        write("image", named[0])
    write("running", "true")
elif args[0] == "run":
    # Runs what the image would run on the mounted folder, without the image.
    import pathlib, subprocess
    mount = next(a for a in args if a.startswith("--volume=")).split("=", 1)[1].split(":")
    entry = next(a for a in args if a.startswith("--entrypoint=")).split("=", 1)[1]
    if entry == "/bin/sh":
        script = args[args.index("-c") + 1]
        lines = sys.stdin.read().replace(mount[1], mount[0])
        git = {**os.environ, "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}
        sys.exit(subprocess.run(["sh", "-c", script], input=lines, text=True, env=git).returncode)
    # The app opens (and changes) the database of the folder it is given.
    import sqlite3
    with sqlite3.connect(next(pathlib.Path(mount[0]).rglob("*.db"))) as database:
        database.execute("CREATE TABLE opened_by_the_image (id INTEGER)")
    print("opened")
else:
    sys.exit(f"docker {args}: not in this test")
"""
)

# The real rsync, counted. "rsync N" in the hooks is the Nth call that copies (measuring calls are not counted).
RSYNC = (
    PYTHON
    + COUNTED
    + r"""
args = sys.argv[1:]
if "--dry-run" not in args:
    step("rsync", " ".join(args))
real = os.environ["BACKUP_RSYNC"]
os.execv(real, [real, *args])
"""
)

# For a machine without rsync (the CI image), or with BACKUP_TEST_RSYNC_STANDIN=1: the calls the program makes, done
# in Python. Copies a tree with modes and times, links what is the same in --link-dest, and says what differs.
RSYNC_STANDIN = (
    PYTHON
    + r"""
import os, stat, sys
options = [a for a in sys.argv[1:] if a.startswith("-")]
source, target = [a for a in sys.argv[1:] if not a.startswith("-")]
known = {"-aHAX", "--numeric-ids", "--modify-window=-1", "--dry-run", "--stats", "--no-human-readable", "--checksum",
         "--delete", "--itemize-changes", "--out-format=%i %l"}
links = [o.split("=", 1)[1] for o in options if o.startswith("--link-dest=")]
left_out = {o.split("=/", 1)[1] for o in options if o.startswith("--exclude=/")}
unknown = [o for o in options if o not in known and not o.startswith(("--link-dest=", "--exclude=/"))]
if unknown:
    sys.exit(f"this stand-in does not know {unknown}")
dry, total, moved = "--dry-run" in options, 0, 0
if source.endswith("/"):
    pairs = [(source.rstrip("/"), target.rstrip("/"), "")]
else:
    pairs = [(source, os.path.join(target, os.path.basename(source)), os.path.basename(source))]
def same(path, other):
    if not os.path.lexists(other):
        return False
    a, b = os.lstat(path), os.lstat(other)
    alike = (a.st_mode, a.st_uid, a.st_gid, a.st_size) == (b.st_mode, b.st_uid, b.st_gid, b.st_size)
    if "--checksum" in options:
        import filecmp
        return alike and filecmp.cmp(path, other, shallow=False)
    return alike and a.st_mtime_ns == b.st_mtime_ns
if not dry:
    import shutil
folders = []
for top, goal, prefix in pairs:
    if os.path.islink(top) or not os.path.isdir(top):
        top, goal, prefix, only = os.path.dirname(top), os.path.dirname(goal), "", os.path.basename(top)
        tree = [(top, [], [only])]
    else:
        tree = os.walk(top)
    for base, names, files in tree:
        inside = os.path.relpath(base, top)
        names[:] = [n for n in names if os.path.normpath(os.path.join(inside, n)) not in left_out]
        place = os.path.normpath(os.path.join(goal, inside))
        if not dry:
            os.makedirs(place, exist_ok=True)
            folders.append((base, place))
        for name in files + [n for n in names if os.path.islink(os.path.join(base, n))]:
            path, out = os.path.join(base, name), os.path.join(place, name)
            if os.path.normpath(os.path.join(inside, name)) in left_out:
                continue
            state = os.lstat(path)
            if "--itemize-changes" in options:
                if os.path.islink(path):
                    if not os.path.islink(out) or os.readlink(out) != os.readlink(path):
                        print("cL " + out)
                elif not same(path, out):
                    print(">f " + out)
                continue
            if stat.S_ISLNK(state.st_mode):
                if not dry:
                    os.symlink(os.readlink(path), out)
                continue
            total += state.st_size
            old = next((o for o in (os.path.join(l, prefix, inside, name) for l in links) if same(path, o)), None)
            if old is None:
                moved += state.st_size
                if "--out-format=%i %l" in options:
                    print(f">f+++++++++ {state.st_size}")
            if dry:
                continue
            if old is not None:
                os.link(os.path.normpath(old), out)
            else:
                shutil.copyfile(path, out)
                shutil.copystat(path, out)
    if "--delete" in options:
        for base, _, files in os.walk(goal):
            for name in files:
                if not os.path.lexists(os.path.join(top, os.path.relpath(base, goal), name)):
                    print("*deleting " + name)
for base, place in reversed(folders):
    shutil.copystat(base, place)
if "--stats" in options:
    print(f"Total file size: {total} bytes\nTotal transferred file size: {moved} bytes")
"""
)

SUDO = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -u|-p) shift 2;; -*) shift;; *) break;; esac
done
exec "$@"
"""

# Units are files in $BACKUP_UNITS. Starting a service runs its ExecStart and then its ExecStopPost, as systemd does.
SYSTEMCTL = (
    PYTHON
    + r"""
import json, os, pathlib, shlex, subprocess, sys
if sys.argv[1:] == ["--version"]:
    print(os.environ.get("BACKUP_SYSTEMD", "systemd 249 (249.11)") + "\n+PAM +AUDIT")
    sys.exit(0)
units, world = pathlib.Path(os.environ["BACKUP_UNITS"]), pathlib.Path(os.environ["BACKUP_WORLD"])
with (world / "systemctl.log").open("a") as log:
    log.write(" ".join(sys.argv[1:]) + "\n")
state_file = world / "systemd.json"
state = json.loads(state_file.read_text()) if state_file.exists() else {}
args = [a for a in sys.argv[1:] if not a.startswith("-")]
action, unit = args[0], (args + [""])[1]
mine = state.setdefault(unit, {"active": False, "enabled": False})
path = units / unit
if action == "show" and "--property=NextElapseUSecRealtime" in sys.argv:
    print("Thu 2026-01-01 04:30:00 PST")
elif action == "show":
    loaded = path.is_file()
    print(f"Id={unit}\nLoadState={'loaded' if loaded else 'not-found'}")
    print(f"ActiveState={'active' if mine['active'] else 'inactive'}\nSubState=dead")
    print(f"UnitFileState={'enabled' if mine['enabled'] else 'disabled'}")
elif action == "is-enabled":
    print("enabled" if mine["enabled"] else "disabled")
    sys.exit(0 if mine["enabled"] else 1)
elif action in ("enable", "disable"):
    mine["enabled"] = action == "enable"
elif action == "stop":
    mine["active"] = False
elif action in ("start", "restart") and unit.endswith(".timer"):
    mine["active"] = True
elif action in ("start", "restart"):
    lines = path.read_text().splitlines()
    codes = []
    needed = [line.split("=", 1)[1] for line in lines if line.startswith("ConditionPathExists=")]
    if not all(map(os.path.exists, needed)):
        sys.exit(0)
    for kind in ("ExecStart=", "ExecStopPost="):
        for line in lines:
            if line.startswith(kind):
                words = shlex.split(line.split("=", 1)[1])
                if not os.path.exists(words[0]):
                    words[0] = sys.executable
                codes.append(subprocess.run(words, stdout=(world / "journal.log").open("a"), stderr=2).returncode)
    if any(codes):
        after = [line.split("=", 1)[1] for line in lines if line.startswith("OnFailure=")]
        subprocess.run([sys.executable, __file__, "start", *after], check=False)
        sys.exit(f"Job for {unit} failed because the control process exited with error code.")
state_file.write_text(json.dumps(state))
"""
)


# The tests have one account and may not give a file away. So the folders whose inode is in $BACKUP_WORLD/foreign.json
# look to the program as if account 4242 owned them, until it changes their owner. Everything else is the real thing.
FOREIGN = r"""
import json, os, pathlib, sys
note = pathlib.Path(os.environ["BACKUP_WORLD"]) / "foreign.json"
def inodes():
    try:
        with open(note) as given:
            return json.load(given)
    except FileNotFoundError:
        return []
def seen(real):
    def look(*given, **named):
        state = real(*given, **named)
        if state.st_ino not in inodes():
            return state
        parts = list(state[:10])
        parts[4:6] = [4242, 4242]
        return os.stat_result(parts, {"st_mtime_ns": state.st_mtime_ns})
    return look
change = os.fchown
def fchown(handle, uid, gid):
    change(handle, uid, gid)
    note.write_text(json.dumps([inode for inode in inodes() if inode != real_fstat(handle).st_ino]))
real_fstat = os.fstat
os.stat, os.fstat, os.fchown = seen(os.stat), seen(os.fstat), fchown
sys.argv = sys.argv[1:]
source = sys.stdin.read() if sys.argv[0] == "-" else pathlib.Path(sys.argv[0]).read_text("utf-8")
exec(compile(source, sys.argv[0], "exec"), {"__name__": "__main__", "__file__": sys.argv[0]})
"""


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o755)


class Machine:
    """The temporary machine. Paths: volume (the app's data), deployment, etc (a helper's settings), backups, state."""

    def __init__(self, top: Path) -> None:
        self.top = top
        self.volume, self.deployment = top / "volume", top / "deployment"
        self.helper, self.backups, self.state = top / "etc/helper", top / "disk/backups", top / "state"
        self.bin = top / "bin"
        for folder in (self.bin, self.state, self.deployment, self.helper, self.volume / "packages/ab"):
            folder.mkdir(parents=True)
        self.executables()
        (top / "foreign.py").write_text(FOREIGN)
        (top / "calls.log").write_text("")
        (top / "running").write_text("true")
        (top / "containers").write_text("c0ffee")
        (top / "image").write_text("example.invalid/app:1.2.3")
        self.make_app()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Healthy)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/"
        self.environment = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "BACKUP_WORLD": str(top),
            "BACKUP_IMAGE_ID": IMAGE_ID,
            "BACKUP_RSYNC": self.rsync,
            "http_proxy": "http://127.0.0.1:9/",
        }
        self.settings: dict[str, Any] = {
            "app": "Example",
            "destination": str(self.backups),
            "mount_point": "",
            "keep_days": 14,
            "min_free_gib": 0,
            "state": str(self.state),
            "own": [str(self.state)],
            "project": str(self.deployment),
            "service": "web",
            "answers": self.url,
            "stop_seconds": 1,
            "longest_stop_seconds": 60,
            "docker_seconds": 30,
            "answer_seconds": 5,
            "pause_seconds": 0,
            "sources": [
                {"name": "data", "volume": "example_data"},
                {"name": "deployment", "path": str(self.deployment)},
            ],
            "host_paths": [str(top / "etc/hel*")],
            "accepted_links": [],
            "database": {"source": "data", "paths": ["data/gitea.db", "gitea.db"], "table": "version"},
        }

    def executables(self) -> None:
        real = shutil.which("rsync")
        if real is None or os.environ.get("BACKUP_TEST_RSYNC_STANDIN") == "1":
            real = str(self.bin / "rsync-standin")
            executable(Path(real), RSYNC_STANDIN)
        self.rsync = real
        for name, text in (("docker", DOCKER), ("rsync", RSYNC), ("sudo", SUDO), ("systemctl", SYSTEMCTL)):
            executable(self.bin / name, text)

    def make_app(self) -> None:
        """Data laid out as Forgejo lays out its volume. Modes are set, so the umask of the tests does not matter."""
        (self.volume / "custom/conf").mkdir(parents=True)
        (self.volume / "custom/conf/app.ini").write_text(
            "APP_NAME = Example\n[repository]\nROOT = /var/lib/gitea/git/repositories\n"
            f"[security]\nSECRET_KEY = {SECRET}\n"
        )
        (self.volume / "custom/conf/app.ini").chmod(0o644)
        (self.volume / "packages/ab/blob").write_bytes(os.urandom(200_000))
        self.database = self.volume / "data/gitea.db"
        self.database.parent.mkdir()
        self.sql(
            "CREATE TABLE version (id INTEGER, version INTEGER)",
            "INSERT INTO version VALUES (1, 305)",
            'CREATE TABLE "user" (id INTEGER, lower_name TEXT)',
            "INSERT INTO \"user\" VALUES (1, 'owner')",
            "CREATE TABLE repository (id INTEGER, owner_id INTEGER, lower_name TEXT, status INTEGER)",
            "INSERT INTO repository VALUES (1, 1, 'one', 0), (2, 1, 'empty', 0), (3, 1, 'being-migrated', 1)",
            "CREATE TABLE note (text TEXT)",
        )
        self.database.chmod(0o640)
        self.repositories = self.volume / "git/repositories/owner"
        self.repositories.mkdir(parents=True)
        for name in ("one", "empty"):
            self.git("init", "-q", "--bare", str(self.repositories / f"{name}.git"))
        tree = self.top / "tree"
        self.git("clone", "-q", str(self.repositories / "one.git"), str(tree))
        (tree / "README").write_text("hello\n")
        self.git("-C", str(tree), "add", "README")
        self.git("-C", str(tree), "commit", "-q", "-m", "first")
        self.git("-C", str(tree), "push", "-q", "origin", "HEAD")
        (self.deployment / "compose.yml").write_text("name: example\n")
        (self.helper / "password").write_text(SECRET)
        (self.helper / "password").chmod(0o600)

    def git(self, *arguments: str) -> None:
        names = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
        quiet = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null"}
        subprocess.run(
            ["git", *arguments],
            env={**os.environ, **dict.fromkeys(names, "example@example.invalid"), **quiet},
            check=True,
            capture_output=True,
        )

    def sql(self, *statements: str) -> None:
        connection = sqlite3.connect(self.database)
        with connection:
            for statement in statements:
                connection.execute(statement)
        connection.close()

    def hook(self, **hooks: str) -> None:
        """hook(rsync_3="exit 1") puts a shell command before the third copying rsync call from now on."""
        (self.top / "calls.log").write_text("")
        shutil.rmtree(self.top / "hooks", ignore_errors=True)
        (self.top / "hooks").mkdir()
        for call, command in hooks.items():
            (self.top / "hooks" / call.replace("_", " ")).write_text(command)

    def config(self, **changes: Any) -> Path:
        path = self.top / "config.json"
        path.write_text(json.dumps({**self.settings, **changes}))
        return path

    def foreign(self, *folders: Path) -> None:
        """From now on these folders belong to another account, as far as the program can see."""
        (self.top / "foreign.json").write_text(json.dumps([folder.stat().st_ino for folder in folders]))

    def run(self, action: str = "run", **changes: Any) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-I", str(self.top / "foreign.py"), str(PROGRAM), action, str(self.config(**changes))],
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )

    def calls(self, kind: str) -> list[str]:
        lines = (self.top / "calls.log").read_text().splitlines()
        return [line.split(" ", 1)[1] for line in lines if line.startswith(kind + " ")]

    @property
    def runs(self) -> bool:
        return (self.top / "running").read_text() == "true"

    def names(self) -> list[str]:
        """Everything in the backup folder, so also what a failed run left behind."""
        left = [p.name for p in self.backups.iterdir()] if self.backups.exists() else []
        return sorted(name for name in left if name != ".backups-of")

    def keep(self) -> None:
        """Remember this machine as it is now: every file with its times, its environment and its settings."""
        self.kept = self.top.with_name(f"{self.top.name}.kept")
        subprocess.run(["cp", "-a", str(self.top), str(self.kept)], check=True)
        self.kept_values = {name: copy.deepcopy(value) for name, value in vars(self).items() if isinstance(value, dict)}

    def back(self) -> None:
        """The machine of keep() again, in the same place, whatever a test did to it since."""
        # Also folders that a test closed to every account.
        subprocess.run(["chmod", "-R", "u+rwX", str(self.top)], check=True)
        shutil.rmtree(self.top)
        subprocess.run(["cp", "-a", str(self.kept), str(self.top)], check=True)
        vars(self).update(copy.deepcopy(self.kept_values))

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# The tests' "root": files owned by root are owned by the account running the tests.
AS_ROOT = ROOT / "tests/data/bin/python-as-root"
PACKAGE = """#!/usr/bin/python
import os
from ansible.module_utils.basic import AnsibleModule
module = AnsibleModule(argument_spec={"name": {"type": "list"}, "state": {"type": "str"}})
with open(os.path.join(os.environ["BACKUP_WORLD"], "packages.log"), "a") as log:
    log.write(" ".join(module.params["name"]) + "\\n")
module.exit_json(changed=False)
"""


class Host(Machine):
    """The machine as a host for real Ansible, with this collection installed. A test of another collection's role
    adds that collection to COLLECTIONS and calls play() with its own tasks."""

    def __init__(self, top: Path, **collections: Path) -> None:
        super().__init__(top)
        self.units = top / "units"
        self.units.mkdir()
        self.state.rmdir()  # the role makes it
        modules = top / "collections/ansible_collections/standin/test/plugins/modules"
        modules.mkdir(parents=True)
        (modules / "package.py").write_text(PACKAGE)
        ours = top / "collections/ansible_collections/cookscodeinc"
        ours.mkdir()
        for name, place in {"utils": ROOT, **collections}.items():
            (ours / name).symlink_to(place)
        # The modules' Python: the tests' own. It also stands in for /usr/bin/python3, so that foreign() counts.
        executable(
            self.bin / "python",
            f"#!{sys.executable}\n"
            "import os, runpy, subprocess, sys\n"
            "real = subprocess.Popen.__init__\n"
            "def init(self, args, *more, **named):\n"
            "    words = [os.fsdecode(word) for word in args] if isinstance(args, list) else ['']\n"
            "    if words[0] == '/usr/bin/python3':\n"
            f"        args = [sys.executable, *([] if '-c' in words else ['-I', {str(top / 'foreign.py')!r}]),\n"
            "                *(words[1:] if '-c' in words else words[2:])]\n"
            "    real(self, args, *more, **named)\n"
            "subprocess.Popen.__init__ = init\n"
            f"sys.argv.insert(0, {str(AS_ROOT)!r})\n"
            "sys.argv.pop(1)\n"
            f"runpy.run_path({str(AS_ROOT)!r}, run_name='__main__')\n",
        )
        self.environment.update(
            BACKUP_UNITS=str(self.units),
            ANSIBLE_COLLECTIONS_PATH=str(top / "collections"),
            ANSIBLE_BECOME_EXE=str(self.bin / "sudo"),
            ANSIBLE_LOCALHOST_WARNING="False",
            ANSIBLE_NOCOLOR="1",
            ANSIBLE_PIPELINING="True",
            ANSIBLE_LOCAL_TEMP=str(top / "atmp"),
            ANSIBLE_REMOTE_TEMP=str(top / "rtmp"),
        )
        # Where the helper installs, instead of /opt, /etc and /var/lib.
        self.paths = {name: str(top / name) for name in ("install", "config", "state", "units", "stamps")}
        self.variables: dict[str, Any] = {
            "ansible_connection": "local",
            "ansible_python_interpreter": str(self.bin / "python"),
            "ansible_package_use": "standin.test.package",
            "container_app_backup_paths": self.paths,
        }

    def play(self, tasks: list[dict[str, Any]], *, check: bool = False, **changes: Any) -> tuple[int, str]:
        play = [{"hosts": "localhost", "gather_facts": False, "tasks": tasks}]
        (self.top / "play.yml").write_text(json.dumps(play))
        (self.top / "vars.json").write_text(json.dumps({**self.variables, **changes}))
        program = Path(sys.executable).parent / "ansible-playbook"
        done = subprocess.run(
            [str(program), "-i", "localhost,", "-e", f"@{self.top / 'vars.json'}", str(self.top / "play.yml")]
            + (["--check"] if check else []),
            cwd=self.top,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
        said = done.stdout + done.stderr
        assert SECRET not in said
        return done.returncode, said

    def files(self) -> list[str]:
        """What the role installed."""
        folders = [self.top / name for name in ("install", "config", "units")]
        return sorted(str(p.relative_to(self.top)) for f in folders if f.exists() for p in f.iterdir())

    def systemctl(self) -> list[str]:
        """What systemctl was asked since the last time."""
        log = self.top / "systemctl.log"
        said = log.read_text().splitlines() if log.exists() else []
        log.write_text("")
        return said


class Healthy(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()

    def log_message(self, *_arguments: Any) -> None:
        """Quiet."""


def machine(top: Path) -> Iterator[Machine]:
    made = Machine(top)
    try:
        yield made
    finally:
        made.close()


def tree(top: Path, *, times: bool = True) -> dict[str, tuple]:
    """Every file and folder below top with its mode, its time and its content (or where a link points)."""
    found = {}
    for path in sorted(top.rglob("*")):
        state = path.lstat()
        content = os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None
        found[str(path.relative_to(top))] = (
            state.st_mode,
            state.st_mtime_ns if times and not path.is_symlink() else 0,
            content,
        )
    return found
