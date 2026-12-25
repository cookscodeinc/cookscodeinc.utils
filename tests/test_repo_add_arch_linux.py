# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""repo_add on Arch Linux: pacman reads the entry, and a machine keeps a pacman.conf that pacman can read.

The whole role runs with real Ansible on made-up machines, all of them in one run, and then once more. No pacman is
needed: a stand-in reads pacman.conf the way its manual describes it, with the files of its Include lines. Where the
manual asks for a name that is used once, a second one is an error here; it does not say what an Include without a file
does, so that is one too.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
# Files owned by root are owned by the account running the tests.
AS_ROOT = ROOT / "tests/data/bin/python-as-root"
CONF, OWN = "pacman.conf", "pacman.d/custom/example.conf"
SERVER = "https://packages.example.com/$repo/os/$arch"
CORE = "[options]\nArchitecture = auto\n\n[core]\nInclude = /etc/pacman.d/mirrorlist\n"
INCLUDE = "Include = /etc/pacman.d/custom/*.conf\n"
SECTION = f"[example]\nSigLevel = Required\nServer = {SERVER}\n"
MIRRORS = {"pacman.d/mirrorlist": "Server = https://mirror.example.org/$repo\n"}
OTHER = {"pacman.d/custom/other.conf": SECTION.replace("[example]", "[other]")}
INSTALLED = {CONF: f"{CORE}{INCLUDE}", OWN: SECTION}


def pacman_reads(root: Path) -> dict[str, list[str]]:
    """The repositories in pacman's order, with their servers."""
    found: dict[str, list[str]] = {}
    section = ""

    def read(path: str) -> None:
        nonlocal section
        for line in (one.strip() for one in Path(path).read_text().splitlines()):
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1]
                if section != "options":
                    assert section not in found, f"{section} is there twice"
                    found[section] = []
            elif line.startswith("Include"):
                pattern = line.split("=", 1)[1].strip()
                files = sorted(glob.glob(f"{root}{pattern}"))
                assert files, f"{pattern} finds no file"
                for name in files:
                    read(name)
            elif line.startswith("Server"):
                found[section].append(line.split("=", 1)[1].strip())

    read(str(root / "etc" / CONF))
    return found


STANDIN = """#!/usr/bin/python3
# WANT_JSON
import json, os, sys
args = json.load(open(sys.argv[1]))
with open(os.environ["MACHINE_ROOT"] + "/calls", "a") as calls:
    calls.write("refresh\\n" if args.get("update_cache") else "package\\n")
print(json.dumps({"changed": bool(args.get("update_cache"))}))
"""


ASKED = {"repo_add_arch_server": SERVER, "repo_add_arch_sig_level": "Required"}
ONLY_SERVER = {"repo_add_arch_server": SERVER}


class Start(NamedTuple):
    """The files under /etc before the run, and the state that is asked for."""

    files: dict[str, str]
    state: str = "present"
    name: str = "example"
    given: dict[str, str] = ASKED
    where: str = "role"  # or "inventory" or "play"


MACHINES = {
    "nothing-there": Start({CONF: CORE}),
    "beside-another": Start({CONF: f"{CORE}{INCLUDE}", **OTHER}),
    "installed": Start(INSTALLED),
    "line-in-another-spelling": Start(
        {**INSTALLED, CONF: f"{CORE}  Include=/etc/pacman.d/custom/*.conf\n"}
    ),
    "line-is-a-remark": Start({CONF: f"{CORE}#{INCLUDE}"}),
    "in-the-main-file": Start({CONF: f"{CORE}\n [example] \nServer = {SERVER}\n"}),
    "in-another-file": Start(
        {CONF: f"{CORE}{INCLUDE}", "pacman.d/custom/mine.conf": f"# x\n{SECTION}"}
    ),
    "a-name-that-looks-alike": Start(
        {CONF: f"{CORE}\n[my-repo]\nServer = {SERVER}\n#[my.repo]\n"}, name="my.repo"
    ),
    "remove": Start(INSTALLED, "absent"),
    "remove-beside-another": Start({**INSTALLED, **OTHER}, "absent"),
    "remove-other-spelling": Start(
        {**INSTALLED, CONF: f"{CORE}Include=/etc/pacman.d/custom/*.conf\n"}, "absent"
    ),
    "remove-nothing": Start({CONF: CORE}, "absent"),
    "remove-without-settings": Start(INSTALLED, "absent", given={}),
    "set-in-the-inventory": Start({CONF: CORE}, given=ASKED, where="inventory"),
    "set-in-the-play": Start({CONF: CORE}, given=ASKED, where="play"),
    "no-level": Start({CONF: CORE}, given=ONLY_SERVER, where="inventory"),
    "no-server": Start({CONF: CORE}, given={}),
}


class Seen(NamedTuple):
    failed: bool
    changed: int
    said: str
    refreshed: int
    files: dict[str, str]


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> list[dict[str, Seen]]:
    """Every machine before the role, after one run of it, and after the next one."""
    base = tmp_path_factory.mktemp("arch")
    collection = base / "coll/ansible_collections/cookscodeinc/utils"
    shutil.copytree(
        ROOT / "roles/repo_add",
        collection / "roles/repo_add",
        ignore=shutil.ignore_patterns("molecule"),
    )
    shutil.copytree(
        ROOT / "plugins",
        collection / "plugins",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    for path in (collection / "roles").rglob("*.yml"):
        text = path.read_text(encoding="utf-8")
        text = re.sub(r'"/etc/pacman', '"{{ machine_root }}/etc/pacman', text)
        text = text.replace("community.general.pacman:", "ansible.legacy.standin:")
        text = text.replace(
            "ansible.builtin.package:\n", "ansible.legacy.standin:\n"
        )  # Ansible's own asks the machine for its package manager
        path.write_text(text, encoding="utf-8")
    (base / "library").mkdir()
    (base / "library/standin.py").write_text(STANDIN)
    hosts = {}
    for name, start in MACHINES.items():
        root = base / "machines" / name
        for file, text in {**MIRRORS, **start.files}.items():
            (root / "etc" / file).parent.mkdir(parents=True, exist_ok=True)
            (root / "etc" / file).write_text(
                text.replace("/etc/pacman.d", f"{root}/etc/pacman.d")
            )
            (root / "etc" / file).chmod(0o644)
        if (root / "etc" / OWN).parent.exists():
            (root / "etc" / OWN).parent.chmod(0o775)
        hosts[name] = {
            "machine_root": str(root),
            "its_state": start.state,
            "its_name": start.name,
            **(start.given if start.where == "inventory" else {}),
        }
    facts = {"os_family": "Archlinux", "distribution": "Archlinux"}
    settings = {f"ansible_{name}": value for name, value in facts.items()} | {
        "ansible_become": False,
        "ansible_connection": "local",
        "ansible_python_interpreter": str(AS_ROOT),
    }
    repository = {
        "repo_add_id": "{{ its_name }}",
        "repo_add_name": "Example",
        "repo_add_state": "{{ its_state }}",
    }
    role = {"name": "cookscodeinc.utils.repo_add"}
    plays = []
    for name, start in MACHINES.items():
        on_the_role = start.given if start.where == "role" else {}
        include = {
            "ansible.builtin.include_role": role,
            "vars": {**repository, **on_the_role},
        }
        play_vars = start.given if start.where == "play" else {}
        same = [
            play
            for play in plays
            if include in play["tasks"] and play["vars"] == play_vars
        ]
        if same:
            same[0]["hosts"].append(name)
            continue
        play = {
            "hosts": [name],
            "gather_facts": False,
            "environment": {"MACHINE_ROOT": "{{ machine_root }}"},
            "vars": play_vars,
            "tasks": [
                {"ansible.builtin.set_fact": {**facts, "cacheable": True}},
                include,
            ],
        }
        plays.append(play)
    dumper = yaml.SafeDumper
    dumper.ignore_aliases = lambda *_: True
    (base / "play.yml").write_text(yaml.dump(plays, Dumper=dumper))
    (base / "inventory.yml").write_text(
        yaml.safe_dump({"all": {"hosts": hosts, "vars": settings}})
    )
    programs = Path(sys.executable).parent
    env = {
        **os.environ,
        "PATH": f"{programs}:{os.environ['PATH']}",
        "ANSIBLE_COLLECTIONS_PATH": str(base / "coll"),
        "ANSIBLE_LIBRARY": str(base / "library"),
        "ANSIBLE_FORKS": "2",
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_NOCOWS": "1",
        "ANSIBLE_PIPELINING": "1",
    }

    def seen(name: str, output: str) -> Seen:
        root = base / "machines" / name
        recap = re.search(
            rf"^{name} +: .*changed=(\d+).* failed=(\d+)", output, re.MULTILINE
        )
        said = [
            json.loads(line.split(" => ", 1)[1]).get("msg", "")
            for line in output.splitlines()
            if f"[{name}]: FAILED! => " in line
        ]
        calls = root / "calls"
        refreshed = calls.read_text().count("refresh") if calls.exists() else 0
        calls.unlink(missing_ok=True)
        files = {
            str(path.relative_to(root / "etc")): path.read_text().replace(str(root), "")
            for path in sorted((root / "etc").rglob("*"))
            if path.is_file()
        }
        changed, failed = (int(recap[1]), recap[2] != "0") if recap else (0, False)
        return Seen(
            failed, changed, " ".join(said).replace(str(root), ""), refreshed, files
        )

    states = [{name: seen(name, "") for name in MACHINES}]
    command = [str(programs / "ansible-playbook"), "-i", str(base / "inventory.yml")]
    for _ in range(2):
        done = subprocess.run(
            [*command, str(base / "play.yml")],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert "PLAY RECAP" in done.stdout, done.stdout + done.stderr
        states.append({name: seen(name, done.stdout) for name in MACHINES})
    return states


def read_by_pacman(tmp_path: Path, run: Seen) -> dict[str, list[str]]:
    for file, text in run.files.items():
        (tmp_path / "etc" / file).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "etc" / file).write_text(text)
    return pacman_reads(tmp_path)


@pytest.mark.parametrize(
    ("name", "repositories"),
    [
        ("nothing-there", ["core", "example"]),
        ("beside-another", ["core", "example", "other"]),
        ("line-is-a-remark", ["core", "example"]),
        ("a-name-that-looks-alike", ["core", "my-repo", "my.repo"]),
    ],
)
def test_pacman_reads_the_repository_after_the_others(
    runs: list[dict[str, Seen]], tmp_path: Path, name: str, repositories: list[str]
) -> None:
    before, first, second = (state[name] for state in runs)
    assert not first.failed, first.said
    found = read_by_pacman(tmp_path, first)
    assert list(found) == repositories
    assert found[MACHINES[name].name] == [SERVER]
    kept = {file: text for file, text in before.files.items() if file != CONF}
    assert kept.items() <= first.files.items()
    assert first.files[CONF].startswith(before.files[CONF]), "nothing in it is changed"
    assert first.refreshed == 1
    assert (second.failed, second.changed, second.refreshed) == (False, 0, 0)
    assert second.files == first.files


@pytest.mark.parametrize(
    ("name", "level"),
    [
        ("nothing-there", "Required"),
        ("set-in-the-inventory", "Required"),
        ("set-in-the-play", "Required"),
        ("no-level", "Required DatabaseOptional"),
    ],
)
def test_the_settings_count_wherever_they_are(
    runs: list[dict[str, Seen]], name: str, level: str
) -> None:
    """And where no level is set, only signed packages are taken."""
    _, first, second = (state[name] for state in runs)
    assert not first.failed, first.said
    assert first.files[OWN] == SECTION.replace("= Required\n", f"= {level}\n")
    assert (second.failed, second.changed) == (False, 0)


def test_without_a_server_the_run_stops_before_the_first_change(
    runs: list[dict[str, Seen]],
) -> None:
    before, *after = (state["no-server"] for state in runs)
    for run in after:
        assert run.failed and run.changed == 0 and run.files == before.files
        assert "repo_add_arch_server is empty, so nothing was changed" in run.said


@pytest.mark.parametrize("name", ["installed", "line-in-another-spelling"])
def test_the_line_is_there_once(runs: list[dict[str, Seen]], name: str) -> None:
    _, first, second = (state[name] for state in runs)
    assert not first.failed, first.said
    assert first.files == INSTALLED | MIRRORS
    assert (first.changed > 0) == bool(first.refreshed) == (name != "installed")
    assert (second.failed, second.changed) == (False, 0)


@pytest.mark.parametrize(
    ("name", "place"),
    [
        ("in-the-main-file", "/etc/pacman.conf, line 7"),
        ("in-another-file", "/etc/pacman.d/custom/mine.conf, line 2"),
    ],
)
def test_a_name_that_is_taken_stops_the_run_before_the_first_change(
    runs: list[dict[str, Seen]], name: str, place: str
) -> None:
    before, *after = (state[name] for state in runs)
    for run in after:
        assert run.failed and run.changed == 0 and run.files == before.files
        assert f"[example] is a repository already in {place}" in run.said, run.said


@pytest.mark.parametrize(
    ("name", "conf", "repositories"),
    [
        ("remove", CORE, ["core"]),
        ("remove-other-spelling", CORE, ["core"]),
        ("remove-beside-another", f"{CORE}{INCLUDE}", ["core", "other"]),
        ("remove-nothing", CORE, ["core"]),
        ("remove-without-settings", CORE, ["core"]),
    ],
)
def test_removing_leaves_a_configuration_that_pacman_reads(
    runs: list[dict[str, Seen]],
    tmp_path: Path,
    name: str,
    conf: str,
    repositories: list[str],
) -> None:
    before, first, second = (state[name] for state in runs)
    assert not first.failed, first.said
    assert first.files == {
        file: text for file, text in before.files.items() if file != OWN
    } | {CONF: conf}
    assert list(read_by_pacman(tmp_path, first)) == repositories
    assert first.refreshed == (OWN in before.files)
    assert (second.failed, second.changed, second.refreshed) == (False, 0, 0)
