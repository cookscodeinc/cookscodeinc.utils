# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""repo_add on a Debian or Ubuntu machine that has the repository already, in another of apt's files.

What apt says about the files comes from the real apt-get: it reads the sources of a scratch folder and fetches nothing. A machine without apt-get fails these tests: they are never skipped.
The first half gives it the entries of a table and compares its answer with the module's. In the second half the whole
role runs with real Ansible on made-up machines, all of them in one run, and then once more. Stand-ins there: gpg (the
key is a text file) and the modules apt and package, which ask the real apt-get whether it can read the sources and then
do what was seen with a real repository: a key that does not fit is an error only while apt has no older Release file of
the repository, and a server that does not answer is a warning of apt-get, but Ansible's module stops there. The role
must not depend on that, so some of the machines have a module that goes on.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import yaml

from modules.find_apt_entries_module import find

ROOT = Path(__file__).resolve().parents[1]
AS_ROOT = (
    ROOT / "tests/data/bin/python-as-root"
)  # files owned by root are owned by the account running the tests

URI, SUITE = "https://packages.example.com/debian", "stable"
RELEASE = "packages.example.com_debian_dists_stable_InRelease"
OWN, MAIN = "sources.list.d/example.sources", "sources.list"
LINE = f"deb [signed-by=/keys/other.asc] {URI} {SUITE} main\n"
PARAGRAPH = f"Types: deb\nURIs: {URI}\nSuites: {SUITE}\nComponents: main\nSigned-By: /keys/other.asc\n"
OTHERS = "deb https://deb.example.org/debian bookworm main\n"
KEY_BLOCK = "\n -----BEGIN PGP PUBLIC KEY BLOCK-----\n .\n mQ\n -----END PGP PUBLIC KEY BLOCK-----"
CONFLICT = "Conflicting values set for option"


def make(root: Path, files: dict[str, str]) -> None:
    """A folder that is the root of a machine, for apt too. "/keys" in a text is the machine's folder of keys."""
    for folder in ("apt/sources.list.d", "apt/keyrings", "yum.repos.d"):
        (root / "etc" / folder).mkdir(parents=True)
    for folder in ("var/lib/apt/lists/partial", "var/cache/apt", "tmp"):
        (root / folder).mkdir(parents=True)
    (root / "status").touch()
    settings = {
        "Etc": "etc/apt",
        "State": "var/lib/apt",
        "State::status": "status",
        "Cache": "var/cache/apt",
    }
    lines = [f'Dir::{name} "{root}/{path}";' for name, path in settings.items()]
    (root / "apt.conf").write_text(
        "\n".join([*lines, 'APT::Architecture "amd64";', ""])
    )
    for name, text in ({MAIN: OTHERS} | files).items():
        path = root / ("var/lib/apt" if name.startswith("lists/") else "etc/apt") / name
        path.write_text(text.replace("/keys/", f"{root}/etc/apt/keyrings/"))


def apt_says(root: Path) -> tuple[bool, str]:
    """Can apt read the sources, and what does it say or want to fetch?"""
    env = {**os.environ, "APT_CONFIG": str(root / "apt.conf"), "LC_ALL": "C"}
    done = subprocess.run(
        ["apt-get", "--print-uris", "update"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode == 0, done.stdout if done.returncode == 0 else done.stderr


# ── The module: does it see what apt sees? ───────────────────────────────────────────────────────────────────────────

ASIDE, STAYS, STOPS = "is put aside", "stays", "stops the run"
SHARED = "the file has entries of others too"


class Case(NamedTuple):
    what: str
    files: dict[str, str]
    then: str
    where: str = ""
    wanted: dict[str, Any] = {}  # noqa: RUF012  what differs in the role's own entry


def in_a_file(
    what: str, name: str, text: str, then: str, where: str = "", **wanted: Any
) -> Case:
    return Case(what, {f"sources.list.d/{name}": text}, then, where, wanted)


DATED = LINE.replace("other.asc", "example.asc valid-until-max=5")
FLAT: dict[str, Any] = {
    "uris": "https://packages.example.com/deb/",
    "suites": "/",
    "components": "",
}
CASES = [
    in_a_file("one line", "other.list", LINE, ASIDE),
    in_a_file("a paragraph", "other.sources", PARAGRAPH, ASIDE),
    in_a_file(
        "comments and sources",
        "other.list",
        f"# x\n{LINE}# {OTHERS}{LINE.replace('deb ', 'deb-src ')}",
        ASIDE,
    ),
    in_a_file(
        "a comment at the end", "other.list", LINE.replace("\n", "  # x\n"), ASIDE
    ),
    in_a_file(
        "quotes, spaces and tabs",
        "other.list",
        f'\tdeb [ arch=amd64 ]\t"{URI}/"  {SUITE} main\n',
        ASIDE,
    ),
    in_a_file(
        "small letters and comments",
        "other.sources",
        f"# x\n{PARAGRAPH.lower()}# y\n",
        ASIDE,
    ),
    in_a_file(
        "Windows line ends", "other.sources", PARAGRAPH.replace("\n", "\r\n"), ASIDE
    ),
    in_a_file(
        "http and a password",
        "other.list",
        LINE.replace("https://", "http://me:secret@"),
        ASIDE,
    ),
    in_a_file("no key, read first", "aaa.list", f"deb {URI} {SUITE} main\n", ASIDE),
    in_a_file("no key, read later", "other.list", f"deb {URI} {SUITE} main\n", ASIDE),
    in_a_file(
        "a key in the entry",
        "other.sources",
        PARAGRAPH.replace("/keys/other.asc", KEY_BLOCK),
        ASIDE,
    ),
    in_a_file(
        "trusted", "other.list", f"deb [trusted=yes] {URI} {SUITE} main\n", ASIDE
    ),
    in_a_file(
        "beside others, a date",
        "all.list",
        f"{OTHERS}{DATED}",
        STOPS,
        f"all.list, line 2 ({SHARED})",
    ),
    in_a_file(
        "beside others, a date, read later", "zall.list", f"{OTHERS}{DATED}", STAYS
    ),
    in_a_file("a colon in the name", "a:b.list", LINE, ASIDE),
    in_a_file("the role's name, the old ending", "example.list", LINE, ASIDE),
    in_a_file(
        "flat",
        "other.list",
        "deb [signed-by=/k] https://packages.example.com/deb /\n",
        ASIDE,
        **FLAT,
    ),
    in_a_file(
        "the architecture in the address",
        "other.list",
        f"deb [signed-by=/k] {URI}/amd64 /\n",
        ASIDE,
        uris=f"{URI}/$(ARCH)",
        suites="/",
        components="",
    ),
    in_a_file(
        "a name that apt writes otherwise",
        "other.list",
        "deb http://ppa.example.com/~me/a_b+c x main\n",
        ASIDE,
    )._replace(wanted={"uris": "https://ppa.example.com/~me/a_b+c", "suites": "x"}),
    # Another repository, or nothing that apt reads.
    in_a_file("another suite", "other.list", LINE.replace(SUITE, "testing"), STAYS),
    in_a_file(
        "another path of the server",
        "other.list",
        LINE.replace("/debian", "/ubuntu"),
        STAYS,
    ),
    in_a_file("another port", "other.list", LINE.replace(".com/", ".com:8443/"), STAYS),
    in_a_file("a remark", "other.list", f"# {LINE}", STAYS),
    in_a_file("off", "other.sources", f"{PARAGRAPH}Enabled: no\n", STAYS),
    in_a_file(
        "off after a line of spaces",
        "other.sources",
        f"{PARAGRAPH} \t\nEnabled: no\n",
        STAYS,
    ),
    in_a_file("a name that apt passes over", "other.list.save", LINE, STAYS),
    in_a_file("a space in the name", "an other.list", LINE, STAYS),
    in_a_file("the role's own entry is off", "other.list", LINE, STAYS, enabled=False),
    # The repository, in a place that is not only its own.
    in_a_file(
        "beside others",
        "all.list",
        f"{OTHERS}\n{LINE}",
        STOPS,
        f"all.list, line 3 ({SHARED})",
    ),
    in_a_file(
        "beside a paragraph",
        "all.sources",
        f"{PARAGRAPH.replace('/debian', '/tools')}\n{PARAGRAPH}",
        STOPS,
    )._replace(where=f"all.sources, line 8 ({SHARED})"),
    in_a_file(
        "two addresses",
        "all.sources",
        PARAGRAPH.replace(URI, f"{URI}\n https://x"),
        STOPS,
    )._replace(where=f"all.sources, line 2 ({SHARED})"),
    in_a_file(
        "two suites", "all.sources", PARAGRAPH.replace(SUITE, f"{SUITE} testing"), STOPS
    )._replace(where=f"all.sources, line 2 ({SHARED})"),
    in_a_file(
        "beside others, one key",
        "all.list",
        f"{OTHERS}{LINE.replace('other.asc', 'example.asc')}",
        STAYS,
    ),
    Case(
        "the main file, a key",
        {MAIN: f"{OTHERS}{LINE}"},
        STOPS,
        "sources.list, line 2 (apt's main file)",
    ),
    Case(
        "the main file, nothing else in it",
        {MAIN: LINE},
        STOPS,
        "sources.list, line 1 (apt's main file)",
    ),
    Case("the main file, no key", {MAIN: f"{OTHERS}deb {URI} {SUITE} main\n"}, STAYS),
    # More than the role's own entry gives.
    in_a_file(
        "a component", "other.list", LINE.replace("main", "main nightly"), STOPS
    )._replace(where="other.list, line 1 (it also gives nightly)"),
    in_a_file(
        "an architecture", "other.list", LINE.replace("[", "[arch=amd64,i386 "), STOPS
    )._replace(where="other.list, line 1 (it also gives i386)"),
    in_a_file(
        "a component, no contradiction",
        "aaa.list",
        f"deb {URI} {SUITE} nightly\n",
        STAYS,
    ),
    Case(
        "a file of its own and one with others",
        {
            "sources.list.d/other.list": LINE,
            "sources.list.d/all.list": f"{OTHERS}{LINE}",
        },
        STOPS,
        f"all.list, line 2 ({SHARED})",
    ),
]


@pytest.mark.parametrize("case", CASES, ids=[case.what for case in CASES])
def test_the_module_sees_what_apt_sees(tmp_path: Path, case: Case) -> None:
    make(tmp_path, case.files)
    etc, own = tmp_path / "etc/apt", tmp_path / "etc/apt" / OWN
    key = str(etc / "keyrings/example.asc")
    wanted = {
        "uris": URI,
        "suites": SUITE,
        "components": "main",
        "enabled": True,
    } | case.wanted
    places = {
        "main": str(etc / MAIN),
        "directory": str(own.parent),
        "lists": str(tmp_path / "var/lib/apt/lists"),
    }
    answer = find(
        {"path": str(own), "architecture": "amd64", "key": key, **places, **wanted}
    )
    assert answer["readable"] == apt_says(tmp_path)[0]
    assert not answer["foreign"] and answer["earlier"] == (
        [str(etc / name) for name in case.files if name.endswith(".save")]
    )

    assert answer["put_aside"] == (
        [str(etc / name) for name in case.files if "all" not in name]
        if case.then == ASIDE or len(case.files) > 1
        else []
    )
    for path in answer["put_aside"]:
        Path(path).rename(f"{path}.save")
    fields = [("URIs", "uris"), ("Suites", "suites"), ("Components", "components")]
    text = "".join(f"{field}: {wanted[name]}\n" for field, name in fields)
    own.write_text(
        f"Types: deb\n{text}Signed-By: {key}\nEnabled: {'yes' if wanted['enabled'] else 'no'}\n"
    )
    reads, said = apt_says(tmp_path)
    if case.then == STOPS:
        assert [
            place.split("/etc/apt/")[1].removeprefix("sources.list.d/")
            for place in answer["contradicting"]
        ] == [case.where]
        assert not reads and CONFLICT in said, "it stops only where apt could not go on"
    else:
        assert reads and answer["contradicting"] == [], said
        names = [
            Path(name).name
            for name in answer["releases"]
            if name.endswith("_InRelease")
        ]
        assert all(
            f" {name} " in said for name in names if wanted["enabled"]
        ), "apt's own name for the Release file"


# ── The role on whole machines ───────────────────────────────────────────────────────────────────────────────────────

STANDIN = r"""
import json, os, re, subprocess, sys
from pathlib import Path

root = Path(os.environ["MACHINE_ROOT"])
args = json.load(open(sys.argv[1]))
wanted = "https://packages.example.com/debian"


def end(**answer):
    print(json.dumps(answer))
    sys.exit(1 if answer.get("failed") else 0)


env = {**os.environ, "APT_CONFIG": str(root / "apt.conf"), "LC_ALL": "C"}
done = subprocess.run(["apt-get", "--print-uris", "update"], env=env, capture_output=True, text=True)
with open(root / "calls", "a") as calls:
    calls.write("update\n" if args.get("update_cache") else "package\n")
if done.returncode:
    end(failed=True, msg=", ".join(line.replace("E: ", "E:") for line in done.stderr.splitlines() if line[:2] == "E:"))
if args.get("update_cache") and (root / "module-stops").exists():
    end(failed=True, msg="Failed to update apt cache after 5 retries: ")
if args.get("update_cache") and not (root / "no-network").exists():
    keys, etc = [], root / "etc/apt"
    for path in [etc / "sources.list", *sorted((etc / "sources.list.d").iterdir())]:
        if path.suffix in (".list", ".sources"):
            for entry in re.split(r"\n\n" if path.suffix == ".sources" else r"\n", path.read_text()):
                if wanted in entry:
                    keys += re.findall(r"(?i)signed-by[=:]\s*([^\s\]]+)", entry)
    for name in re.findall(r"' (\S+_InRelease) ", done.stdout):
        there = root / "var/lib/apt/lists" / name
        fits = "example" not in name or not keys or Path(keys[0]).read_text() == "the right key\n"
        if fits:
            there.write_text("read\n")
        elif not there.exists():
            end(failed=True, msg="E:The repository '%s stable InRelease' is not signed." % wanted)
end(changed=bool(args.get("update_cache")))
"""
MODULE = "#!/usr/bin/python3\n# WANT_JSON\nimport standin\n"
GPG = '#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in --output) out=$2;; --import) in=$2;; esac; shift; done\ncp "$in" "$out"\n'

OWN_ENTRY = (
    f"X-Repolib-Name: Example\nTypes: deb\nURIs: {URI}\nSuites: {SUITE}\nComponents: main\nArchitectures: amd64\n"
    "Signed-By: /keys/example.asc\nEnabled: yes\n"
)
KEY, OTHER_KEY = "the right key\n", "the right key, in another form\n"
READ = {f"lists/{RELEASE}": "read\n"}
WRITTEN = {OWN: OWN_ENTRY, "keyrings/example.asc": KEY}
OTHER = {"sources.list.d/other.list": LINE, "keyrings/other.asc": KEY}
WRONG_KEY = {"signed_by": "wrong.asc"}
LINE_FORM = f"deb [arch=amd64 signed-by=/keys/example.asc] {URI} {SUITE} main\n"


OTHER_REPO = "[other]\nname=Other\nbaseurl=https://packages.example.com/rpm\ngpgkey=https://example.com/other\n"


class Start(NamedTuple):
    """A machine before the run, and the settings of its entry."""

    files: dict[str, str]
    settings: dict[str, Any] = {}  # noqa: RUF012
    network: bool = True
    modes: dict[str, int] = {}  # noqa: RUF012
    links: tuple[str, ...] = ()  # these files are links to files elsewhere


SAVED = "sources.list.d/other.list.save"


MACHINES = {
    "nothing-there": Start({}),
    "one-line": Start({**OTHER, **READ}),
    "a-paragraph": Start(
        {"sources.list.d/other.sources": PARAGRAPH, "keyrings/other.asc": KEY}
    ),
    "broken": Start({**OTHER, **WRITTEN, **READ}),
    "broken-never-read": Start({**OTHER, **WRITTEN}),
    "broken-wrong-key": Start({**OTHER, **WRITTEN, **READ}, WRONG_KEY),
    "broken-to-be-removed": Start({**OTHER, **WRITTEN, **READ}, {"state": "absent"}),
    "one-key-file": Start(
        {
            "sources.list.d/other.list": LINE.replace("other.asc", "example.asc"),
            "keyrings/example.asc": OTHER_KEY,
        }
    ),
    "beside-others": Start(
        {
            "sources.list.d/all.list": f"{OTHERS}\n{LINE}",
            "keyrings/other.asc": KEY,
            **READ,
        }
    ),
    "broken-beside-others": Start(
        {
            "sources.list.d/all.list": f"{OTHERS}\n{LINE}",
            "keyrings/other.asc": KEY,
            **WRITTEN,
        }
    ),
    "main-file": Start({MAIN: f"{OTHERS}deb {URI} {SUITE} main\n"}),
    "another-suite": Start(
        {
            "sources.list.d/other.list": LINE.replace(SUITE, "testing"),
            "keyrings/other.asc": KEY,
        }
    ),
    "wrong-key": Start({**OTHER, **READ}, WRONG_KEY),
    "wrong-key-one-file": Start(
        {
            "sources.list.d/other.list": LINE.replace("other.asc", "example.asc"),
            "keyrings/example.asc": KEY,
            **READ,
        },
        WRONG_KEY,
    ),
    "own-entry-moves-on": Start(
        {
            **OTHER,
            **WRITTEN,
            OWN: OWN_ENTRY.replace(SUITE, "oldstable"),
            **READ,
            SAVED: "old\n",
        },
        WRONG_KEY,
    ),
    "an-earlier-key-is-aside": Start(
        {
            **OTHER,
            **WRITTEN,
            **READ,
            "keyrings/example.asc.save": "the key the machine had\n",
            f"{OWN}.save": "somebody's older file\n",
        }
    ),
    "two-aside-already": Start(
        {**OTHER, **READ, SAVED: "the second\n", f"{SAVED}~": "the first\n"}
    ),
    "was-cut-off": Start({SAVED: LINE, "keyrings/other.asc": KEY}, WRONG_KEY),
    "two-architectures": Start({**OTHER, **READ}),
    "another-mode-new-key": Start({**WRITTEN, **READ}, WRONG_KEY, modes={OWN: 0o600}),
    "key-with-another-mode-new-suite-no-network": Start(
        {**WRITTEN, OWN: OWN_ENTRY.replace(SUITE, "oldstable")},
        network=False,
        modes={"keyrings/example.asc": 0o600},
    ),
    "key-is-a-link-new-key": Start(
        {**WRITTEN, **READ}, WRONG_KEY, links=("keyrings/example.asc",)
    ),
    "entry-is-a-link-no-network": Start(
        {**WRITTEN, OWN: OWN_ENTRY.replace(SUITE, "oldstable")},
        network=False,
        modes={OWN: 0o640},
        links=(OWN,),
    ),
    "both-are-links-another-mode": Start(
        {**WRITTEN, **READ},
        WRONG_KEY,
        modes={OWN: 0o600},
        links=(OWN, "keyrings/example.asc"),
    ),
    "own-entry-new-suite": Start(
        {**WRITTEN, OWN: OWN_ENTRY.replace(SUITE, "oldstable")}
    ),
    "another-mode": Start({**WRITTEN, **READ}, modes={OWN: 0o600}),
    "broken-one-key-file": Start(
        {
            **WRITTEN,
            "sources.list.d/other.list": LINE.replace(
                "other.asc", "example.asc trusted=yes"
            ),
        },
        WRONG_KEY,
    ),
    "first-time-no-network": Start({}, network=False),
    "new-key-no-network": Start(
        {**WRITTEN, **READ}, {"signed_by": "wrong.asc"}, network=False
    ),
    "older-save": Start({**OTHER, **READ, "sources.list.d/other.list.save": "old\n"}),
    "no-network": Start({**OTHER, **READ}, {}, network=False),
    "alone-wrong-key": Start({}, WRONG_KEY),
    "refresh-was-lost": Start(WRITTEN),
    "new-key-does-not-fit": Start({**WRITTEN, **READ}, WRONG_KEY),
    "own-file-with-others": Start(
        {**WRITTEN, OWN: f"{OWN_ENTRY}\n{PARAGRAPH.replace('/debian', '/tools')}"}
    ),
    "entry-is-off": Start(OTHER, {"enabled": False}),
    "old-debian": Start(OTHER, {"release": "10"}),
    "line-form-asked-for": Start(
        {OWN.replace(".sources", ".list"): LINE_FORM, **READ},
        {"state": "absent", "legacy": True},
    ),
    "wrong-name": Start({}, {"id": "../example"}),
    "red-hat": Start({"../yum.repos.d/other.repo": OTHER_REPO}, {"family": "RedHat"}),
}


class Seen(NamedTuple):
    failed: bool
    changed: int
    files: dict[str, str]
    said: str
    refreshed: int
    reads: bool
    told: str
    modes: dict[str, int]
    links: dict[str, str]


def links(root: Path) -> dict[str, str]:
    etc = root / "etc/apt"
    found = [path for path in etc.rglob("*") if path.is_symlink()]
    return {str(path.relative_to(etc)): os.readlink(path) for path in found}


def modes(root: Path) -> dict[str, int]:
    etc = root / "etc/apt"
    files = [path for path in etc.rglob("*") if path.is_file()]
    return {str(path.relative_to(etc)): path.stat().st_mode & 0o777 for path in files}


def tree(root: Path) -> dict[str, str]:
    """The files under etc/apt and apt's lists, with the names and the "/keys" of make()."""
    found = {}
    for folder in ("etc/apt", "etc/yum.repos.d", "var/lib/apt"):
        for path in sorted((root / folder).rglob("*")):
            if path.is_file():
                found[str(path.relative_to(root / folder))] = path.read_text().replace(
                    f"{root}/etc/apt/keyrings/", "/keys/"
                )
    return found


def machine(root: Path, start: Start) -> dict[str, Any]:
    """Make a machine; what Ansible has to know about it."""
    make(root, start.files)
    for file in start.links:
        path = root / "etc/apt" / file
        path.rename(root / path.name)
        path.symlink_to(f"../../../{path.name}")
    for file, mode in start.modes.items():
        (root / "etc/apt" / file).chmod(mode)
    (root / "right.asc").write_text(KEY)
    (root / "wrong.asc").write_text("a key of somebody else\n")
    if not start.network:
        (root / "no-network").touch()
    if root.name in ("no-network", "first-time-no-network"):
        (root / "module-stops").touch()
    if root.name == "two-architectures":
        (root / "foreign").write_text("i386\n")
    values = {
        "id": "example",
        "state": "present",
        "enabled": True,
        "legacy": None,
        "signed_by": "right.asc",
    }
    values |= {"release": "12", "family": "Debian"} | start.settings
    return {f"its_{key}": value for key, value in values.items()} | {
        "machine_root": str(root)
    }


def stand_ins(base: Path) -> None:
    """The modules and programs that are not the real ones."""
    for folder in ("library", "bin"):
        (base / folder).mkdir()
    (base / "library/standin.py").write_text(STANDIN)
    for module in ("apt", "dnf", "package"):
        (base / f"library/standin_{module}.py").write_text(MODULE)
    (base / "bin/gpg").write_text(GPG)
    (base / "bin/gpg").chmod(0o755)
    (base / "bin/dpkg").write_text(
        '#!/bin/sh\ncat "$MACHINE_ROOT/foreign" 2>/dev/null || true\n'
    )
    (base / "bin/dpkg").chmod(0o755)


@pytest.fixture(scope="module")
def runs(tmp_path_factory: pytest.TempPathFactory) -> list[dict[str, Seen]]:
    """Every machine before the role, after one run of it, and after the next one."""
    base = tmp_path_factory.mktemp("repo_add")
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
        folders = r'"(/etc/apt|/etc/yum.repos.d|/var/lib/apt|/tmp)(?=[/"])'
        text = re.sub(
            folders, r'"{{ machine_root }}\1', path.read_text(encoding="utf-8")
        )
        text = re.sub(
            r"ansible\.builtin\.(apt|dnf|package):\n",
            r"ansible.legacy.standin_\1:\n",
            text,
        )
        text = text.replace(
            "community.general.pacman:", "ansible.legacy.standin_apt:"
        )  # Arch Linux; not needed here
        path.write_text(text, encoding="utf-8")
    stand_ins(base)
    hosts = {
        name: machine(base / "machines" / name, start)
        for name, start in MACHINES.items()
    }
    facts = {"os_family": "{{ its_family }}", "distribution": "{{ its_family }}"}
    facts["distribution_major_version"] = "{{ its_release }}"
    repository = {
        "repo_add_id": "{{ its_id }}",
        "repo_add_name": "Example",
        "repo_add_enabled": "{{ its_enabled }}",
        "repo_add_state": "{{ its_state }}",
        "repo_add_debian_legacy_apt": "{{ its_legacy }}",
        "repo_add_debian_uris": URI,
        "repo_add_debian_suites": SUITE,
        "repo_add_debian_components": "main",
        "repo_add_debian_signed_by": "{{ machine_root }}/{{ its_signed_by }}",
        "repo_add_redhat_baseurl": "https://packages.example.com/rpm",
        "repo_add_redhat_gpgkey": "https://packages.example.com/key",
    }
    settings = {f"ansible_{name}": value for name, value in facts.items()} | {
        "ansible_architecture": "x86_64",
        "ansible_become": False,
        "ansible_connection": "local",
        "ansible_python_interpreter": str(AS_ROOT),
    }
    play = {
        "hosts": "all",
        "gather_facts": False,
        "environment": {"MACHINE_ROOT": "{{ machine_root }}"},
        "tasks": [
            {"ansible.builtin.set_fact": {**facts, "cacheable": True}},
            {
                "ansible.builtin.include_role": {"name": "cookscodeinc.utils.repo_add"},
                "vars": repository,
            },
        ],
    }
    (base / "play.yml").write_text(yaml.safe_dump([play]))
    (base / "inventory.yml").write_text(
        yaml.safe_dump({"all": {"hosts": hosts, "vars": settings}})
    )
    programs = Path(sys.executable).parent
    env = {
        **os.environ,
        "PATH": f"{base}/bin:{programs}:{os.environ['PATH']}",
        "PYTHONPATH": str(base / "library"),
        "ANSIBLE_COLLECTIONS_PATH": str(base / "coll"),
        "ANSIBLE_LIBRARY": str(base / "library"),
        "ANSIBLE_FORKS": "4",
        "ANSIBLE_NOCOLOR": "1",
        "ANSIBLE_NOCOWS": "1",
        "ANSIBLE_PIPELINING": "1",
    }
    ansible = programs / "ansible-playbook"
    command = [
        str(ansible if ansible.exists() else "ansible-playbook"),
        "-i",
        str(base / "inventory.yml"),
    ]

    def seen(name: str, output: str) -> Seen:
        root = base / "machines" / name
        recap = re.search(
            rf"^{name} +: .*changed=(\d+).* failed=(\d+)", output, re.MULTILINE
        )
        said = " ".join(
            line for line in output.splitlines() if f"[{name}]: FAILED" in line
        )
        refreshed = (
            (root / "calls").read_text().count("update")
            if (root / "calls").exists()
            else 0
        )
        (root / "calls").unlink(missing_ok=True)
        changed, failed = (int(recap[1]), recap[2] != "0") if recap else (0, False)
        told = " ".join(
            re.findall(
                rf'^ok: \[{name}\] => \{{\n +"msg": "(.*)"$', output, re.MULTILINE
            )
        )
        return Seen(
            failed,
            changed,
            tree(root),
            said,
            refreshed,
            apt_says(root)[0],
            told,
            modes(root),
            links(root),
        )

    states = [{name: seen(name, "") for name in MACHINES}]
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


def lists(run: Seen) -> dict[str, str]:
    """What apt has read of the other repository and of the suite before this one."""
    return {
        name: text
        for name, text in run.files.items()
        if "deb.example.org" in name or "_oldstable_" in name
    }


def history(runs: list[dict[str, Seen]], name: str) -> tuple[Seen, Seen, Seen]:
    before, first, second = (state[name] for state in runs)
    return before, first, second


@pytest.mark.parametrize(
    ("name", "aside"),
    [
        ("nothing-there", []),
        ("one-line", ["other.list"]),
        ("a-paragraph", ["other.sources"]),
        ("broken", ["other.list"]),
        ("broken-never-read", ["other.list"]),
        ("one-key-file", ["other.list", "../keyrings/example.asc"]),
    ],
)
def test_the_roles_entry_is_the_only_one_and_apt_has_read_it(
    runs: list[dict[str, Seen]], name: str, aside: list[str]
) -> None:
    before, first, second = history(runs, name)
    assert before.reads == (not name.startswith("broken"))
    assert not first.failed, first.said
    assert (
        first.reads
        and first.files[OWN] == OWN_ENTRY
        and first.files["keyrings/example.asc"] == KEY
    )
    assert first.files[f"lists/{RELEASE}"] == "read\n"
    assert [
        file
        for file, text in first.files.items()
        if URI in text and file.endswith((".list", ".sources"))
    ] == [OWN]
    names = [str(Path(os.path.normpath(f"sources.list.d/{file}"))) for file in aside]
    assert not {f"{OWN}.save", "keyrings/other.asc.save"} & set(first.files)
    assert {
        f"{file}.save": before.files[file] for file in names
    }.items() <= first.files.items(), "nothing is lost"
    if name != "one-key-file":
        assert first.files.get("keyrings/other.asc") == before.files.get(
            "keyrings/other.asc"
        )
    assert (second.failed, second.changed, second.refreshed) == (
        False,
        0,
        0,
    ), second.said
    assert second.files == first.files


def test_a_machine_without_another_entry_gets_what_it_always_got(
    runs: list[dict[str, Seen]],
) -> None:
    before, first, second = history(runs, "nothing-there")
    assert first.files == before.files | {**WRITTEN, f"lists/{RELEASE}": "read\n"} | {
        name: text
        for name, text in first.files.items()
        if name.startswith("lists/deb.example.org")
    }
    assert first.refreshed == 1 and second.refreshed == 0


@pytest.mark.parametrize("name", ["beside-others", "broken-beside-others"])
def test_an_entry_beside_others_stops_the_run_before_the_first_change(
    runs: list[dict[str, Seen]], name: str
) -> None:
    before, first, second = history(runs, name)
    for run in (first, second):
        assert (
            run.failed
            and run.changed == 0
            and run.files == before.files
            and run.refreshed == 0
        )
        assert re.search(
            rf"{URI} {SUITE} has an entry already in \S+/etc/apt/sources.list.d/all.list, line 3 \(the file has entries of "
            "others too\\), with another key or other options .* so nothing was changed: take that entry out",
            run.said,
        ), run.said


def test_the_roles_own_file_with_entries_of_others_stops_the_run(
    runs: list[dict[str, Seen]],
) -> None:
    before, first, second = history(runs, "own-file-with-others")
    for run in (first, second):
        assert run.failed and run.changed == 0 and run.files == before.files
        assert re.search(
            r"example.sources, line 11, is an entry of another repository in the file that this",
            run.said,
        )


def test_entries_that_do_not_contradict_stay(runs: list[dict[str, Seen]]) -> None:
    for name in ("main-file", "another-suite"):
        before, first, second = history(runs, name)
        assert not first.failed, first.said
        assert first.reads and first.files[OWN] == OWN_ENTRY
        assert before.files.items() <= first.files.items()
        assert (second.failed, second.changed, second.files) == (False, 0, first.files)


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("wrong-key", "is not signed"),
        ("wrong-key-one-file", "is not signed"),
        ("no-network", "Failed to update apt cache after 5 retries"),
    ],
)
def test_the_other_entry_is_back_when_the_roles_does_not_work(
    runs: list[dict[str, Seen]], name: str, why: str
) -> None:
    before, first, second = history(runs, name)
    for run in (first, second):
        assert (
            run.failed
            and why in run.said
            and "other.list" in run.said
            and " is back." in run.said
        ), run.said
        assert run.reads and OWN not in run.files
        assert (
            run.files["sources.list.d/other.list"]
            == before.files["sources.list.d/other.list"]
        )
        assert not [file for file in run.files if file.endswith(".save")]
        for key in ("keyrings/other.asc", "keyrings/example.asc"):
            assert run.files.get(key) == before.files.get(key)
        assert run.files[f"lists/{RELEASE}"] == "read\n", "apt has what it had"


def test_the_roles_own_earlier_files_are_back_too(runs: list[dict[str, Seen]]) -> None:
    """Its entry was for the suite before this one: the new one beside the other entry would leave apt without sources."""
    before, first, second = history(runs, "own-entry-moves-on")
    old = "sources.list.d/other.list.save"
    for run in (first, second):
        assert run.failed and " is back." in run.said and run.reads, run.said
        kept = {name: text for name, text in before.files.items() if name != old}
        assert run.files == kept | {f"{old}.~1~": before.files[old]} | lists(run)


def test_an_older_file_that_was_put_aside_is_kept(runs: list[dict[str, Seen]]) -> None:
    _, first, _ = history(runs, "older-save")
    assert not first.failed and (first.files[SAVED], first.files[f"{SAVED}.~1~"]) == (
        LINE,
        "old\n",
    ), first.said


@pytest.mark.parametrize("name", ["an-earlier-key-is-aside", "two-aside-already"])
def test_no_file_of_the_machine_is_lost(runs: list[dict[str, Seen]], name: str) -> None:
    before, first, second = history(runs, name)
    assert not first.failed and not second.failed and second.changed == 0, first.said
    texts = [
        text for file, text in before.files.items() if not file.startswith("lists/")
    ]
    assert all(
        texts.count(text) <= list(first.files.values()).count(text) for text in texts
    ), "each text is there"
    for file, text in before.files.items():
        if file.endswith((".save", "~")) and file != SAVED:
            assert first.files[file] == text
    assert second.files == first.files


def test_the_roles_own_entry_moves_on(runs: list[dict[str, Seen]]) -> None:
    """And leaves nothing behind: no copy of the entry before."""
    before, first, second = history(runs, "own-entry-new-suite")
    assert not first.failed and second.changed == 0, first.said
    now = {OWN: OWN_ENTRY, f"lists/{RELEASE}": "read\n"}
    assert first.files == before.files | now | lists(first)


def test_a_mode_that_is_not_the_roles_is_put_right(runs: list[dict[str, Seen]]) -> None:
    before, first, second = history(runs, "another-mode")
    assert not first.failed and first.files == before.files | lists(first), first.said
    assert (before.modes[OWN], first.modes[OWN], second.changed) == (0o600, 0o644, 0)


def test_the_roles_own_entry_gets_its_key_back_where_the_other_stays_aside(
    runs: list[dict[str, Seen]],
) -> None:
    before, first, _ = history(runs, "broken-one-key-file")
    assert first.failed and "other.list stays aside as *.save" in first.said, first.said
    assert not before.reads and first.reads and first.files[f"lists/{RELEASE}"]
    assert {name: before.files[name] for name in WRITTEN}.items() <= first.files.items()


def test_an_entry_that_an_earlier_run_put_aside_is_named(
    runs: list[dict[str, Seen]],
) -> None:
    """That run was cut off after it, so it could not put it back."""
    before, first, _ = history(runs, "was-cut-off")
    assert first.failed and "is not signed" in first.said, first.said
    assert (
        "other.list.save has an entry of this repository that an earlier run put aside"
        in first.said
    )
    assert first.files == before.files | lists(first)


def test_a_second_architecture_is_mentioned(runs: list[dict[str, Seen]]) -> None:
    _, first, second = history(runs, "two-architectures")
    assert not first.failed and "gives amd64 only, not i386" in first.told, first.told
    assert second.told == "" and history(runs, "one-line")[1].told == ""


def test_nothing_is_put_back_where_apt_could_read_nothing_before(
    runs: list[dict[str, Seen]],
) -> None:
    before, first, second = history(runs, "broken-wrong-key")
    assert (
        first.failed
        and "stays aside as *.save" in first.said
        and "is not signed" in first.said
    ), first.said
    assert first.reads and first.files[SAVED] == LINE
    assert {
        name: before.files[name] for name in WRITTEN
    }.items() <= second.files.items(), "its own work, and are back"
    assert (
        second.failed and "is not signed" in second.said
    ), "the next run does not hide it"


@pytest.mark.parametrize(
    "name",
    [
        "alone-wrong-key",
        "first-time-no-network",
        "new-key-does-not-fit",
        "new-key-no-network",
        "another-mode-new-key",
        "key-with-another-mode-new-suite-no-network",
        "key-is-a-link-new-key",
        "entry-is-a-link-no-network",
        "both-are-links-another-mode",
    ],
)
def test_a_repository_that_does_not_work_is_an_error_and_the_machine_stays_as_it_was(
    runs: list[dict[str, Seen]], name: str
) -> None:
    """Its files, what apt has read, and so what every later role can do with apt."""
    before, first, second = history(runs, name)
    why = "is not signed"
    if name == "first-time-no-network":
        why = "Failed to update apt cache after 5 retries"
    elif name.endswith("no-network"):
        why = "apt got no answer from its server"
    for run in (first, second):
        assert (
            run.failed and why in run.said and "are what they were before" in run.said
        ), run.said
        assert run.reads and run.files == before.files | lists(run)
        assert run.modes == before.modes and run.links == before.links


def test_a_refresh_that_was_lost_is_made_up_for(runs: list[dict[str, Seen]]) -> None:
    before, first, second = history(runs, "refresh-was-lost")
    assert f"lists/{RELEASE}" not in before.files
    assert (first.failed, first.changed, first.refreshed) == (False, 0, 1), first.said
    assert first.files[f"lists/{RELEASE}"] == "read\n"
    assert (second.changed, second.refreshed) == (0, 0)


def test_an_entry_that_is_off_leaves_the_others_alone(
    runs: list[dict[str, Seen]],
) -> None:
    before, first, second = history(runs, "entry-is-off")
    assert not first.failed and first.reads, first.said
    assert (
        first.files[OWN] == OWN_ENTRY.replace("yes", "no")
        and before.files.items() <= first.files.items()
    )
    assert (second.changed, second.refreshed) == (0, 0)


def test_the_one_line_form(runs: list[dict[str, Seen]]) -> None:
    own = OWN.replace(".sources", ".list")
    _, first, second = history(runs, "old-debian")
    assert (
        not first.failed and first.files[own] == LINE_FORM and OWN not in first.files
    ), first.said
    assert "sources.list.d/other.list.save" in first.files and second.changed == 0
    _, first, _ = history(runs, "line-form-asked-for")
    assert (
        not first.failed and own not in first.files
    ), "absent removes the form that present wrote"


def test_removing_the_repository_repairs_a_broken_machine(
    runs: list[dict[str, Seen]],
) -> None:
    before, first, second = history(runs, "broken-to-be-removed")
    assert not before.reads and not first.failed, first.said
    assert first.reads and not {OWN, "keyrings/example.asc"} & set(first.files)
    assert (
        first.files["sources.list.d/other.list"] == LINE
    ), "what the role did not write stays"
    assert second.changed == 0


def test_a_name_that_is_no_file_name_is_refused(runs: list[dict[str, Seen]]) -> None:
    before, first, _ = history(runs, "wrong-name")
    assert (
        first.failed
        and "repo_add_id names files" in first.said
        and first.files == before.files
    )


def test_red_hat_gets_its_entry_beside_the_other(runs: list[dict[str, Seen]]) -> None:
    """dnf reads every .repo file for itself: the same address twice is read twice, and contradicts nothing."""
    before, first, second = history(runs, "red-hat")
    assert not first.failed and first.files.items() > before.files.items(), first.said
    assert (
        "[example]\nname=Example\nbaseurl=https://packages.example.com/rpm\n"
        in first.files["example.repo"]
    )
    assert (second.failed, second.changed, second.files) == (False, 0, first.files)
