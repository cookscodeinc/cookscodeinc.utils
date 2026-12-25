#!/usr/bin/python3
#
# find_apt_entries_module.py for cookscodeinc.utils
#
# SPDX-FileCopyrightText: Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: find_apt_entries_module
short_description: Find the entries a machine has for one apt repository
description:
    - Reads the files apt reads its sources from, one line for each entry (.list) or deb822 (.sources), and says what
      stands in the way of one more entry for a repository.
    - Never asks apt, which reads no sources at all while two entries of one repository contradict each other.
    - Two entries are entries of the same repository when they lead to the same Release file, which is what apt
      compares. The component makes no difference, and another suite is another repository.
    - Changes nothing.
version_added: "1.0.0"
author:
    - Jared W. Cook
options:
    path:
        description: The file of the entry to be written.
        type: path
        required: true
    uris:
        description: The addresses of the entry, separated by spaces.
        type: str
        required: true
    suites:
        description: The suites of the entry, separated by spaces.
        type: str
        required: true
    components:
        description: The components of the entry, separated by spaces.
        type: str
        default: ""
    architecture:
        description: The machine's architecture as Debian names it.
        type: str
        required: true
    key:
        description: The key file the entry names.
        type: path
        required: true
    enabled:
        description: Whether apt is to read the entry. One that is off contradicts nothing.
        type: bool
        default: true
    main:
        description: The file apt reads first.
        type: path
        default: /etc/apt/sources.list
    directory:
        description: The folder of the other files.
        type: path
        default: /etc/apt/sources.list.d
    lists:
        description: The folder in which apt keeps what it has read of the repositories.
        type: path
        default: /var/lib/apt/lists
"""

EXAMPLES = r"""
- name: Look for other entries of the repository
  cookscodeinc.utils.find_apt_entries_module:
    path: /etc/apt/sources.list.d/example.sources
    uris: https://packages.example.com/debian
    suites: stable
    components: main
    architecture: amd64
    key: /etc/apt/keyrings/example.asc
  register: entries
"""

RETURN = r"""
put_aside:
    description: The files with nothing but entries that the new one can take the place of, and the key file it writes
      itself when one of them names it.
    returned: always
    type: list
    elements: str
contradicting:
    description: The places of the entries that cannot be taken over and that apt could not read together with the new
      one, each with the reason, such as "/etc/apt/all.list, line 3 (the file has entries of others too)".
    returned: always
    type: list
    elements: str
foreign:
    description: The places of entries of other repositories in the file of the new entry.
    returned: always
    type: list
    elements: str
earlier:
    description: The files with entries of the repository that were put aside before, as FILE.save.
    returned: always
    type: list
    elements: str
every_architecture:
    description: Whether an entry in one of the files to put aside gives every architecture of the machine.
    returned: always
    type: bool
readable:
    description: Whether apt can read the repository's entries as they are now.
    returned: always
    type: bool
read:
    description: Whether apt has read the repository. Always true for an entry that is off.
    returned: always
    type: bool
releases:
    description: The files in which apt keeps the repository's Release file, whether they are there or not.
    returned: always
    type: list
    elements: str
"""

LINE = re.compile(r"\s*deb(?:-src)?\s+(?:\[([^]]*)\]\s*)?([^#]*)")
NAME = re.compile(
    r"[A-Za-z0-9_:-][A-Za-z0-9_.:-]*\.(?:list|sources)"
)  # apt passes over every other name
OFF = ("no", "false", "without", "off", "disable", "0")  # apt's own words
FIELDS = {
    "architectures": "arch",
    "architectures-add": "arch+",
}  # what a line calls them
# Once an entry has one of these, every later entry of the repository has to have the same.
STICKY = ("signed-by", "date-max-future", "valid-until-max", "valid-until-min")
# And these have to be the same in every entry of it.
SAME = (
    "allow-downgrade-to-insecure",
    "allow-insecure",
    "allow-weak",
    "check-date",
    "check-valid-until",
    "inrelease-path",
    "trusted",
)


class Entry(NamedTuple):
    """One entry of a file: a line, or a paragraph of a deb822 file."""

    path: str
    line: int
    releases: set[str]
    components: set[str]
    options: dict[str, str]
    enabled: bool = True

    @property
    def place(self) -> str:
        return f"{self.path}, line {self.line}"

    @property
    def key(self) -> str:
        return self.options.get("signed-by", "")

    @property
    def architectures(self) -> set[str]:
        return set(
            re.split(
                r"[,\s]+",
                f"{self.options.get('arch', '')} {self.options.get('arch+', '')}",
            )
        ) - {""}


def release(uri: str, suite: str, architecture: str) -> str:
    """The name under which apt keeps the Release file of an address and a suite, without its ending."""
    uri, suite = (text.replace("$(ARCH)", architecture) for text in (uri, suite))
    folder = suite.lstrip("/") if suite.endswith("/") else f"dists/{suite}/"
    # http or https, a user and a password make no difference to apt
    address = (
        re.sub(r"^[^:/]*:(//([^/@]*@)?)?", "", uri if uri.endswith("/") else f"{uri}/")
        + folder
    )
    quoted = (
        (
            chr(c)
            if 32 < c < 127 and chr(c) not in '\\|{}[]<>"^~_=!@#$%^&*'
            else f"%{c:02x}"
        )
        for c in address.encode()
    )
    return "".join(quoted).replace("/", "_")


def releases(uris: list[str], suites: list[str], architecture: str) -> set[str]:
    return {release(uri, suite, architecture) for uri in uris for suite in suites}


def lines_of(path: str, architecture: str, text: list[str]) -> Iterator[Entry]:
    for number, line in enumerate(text, 1):
        match = LINE.match(line.replace('"', ""))
        words = match[2].split() if match else []
        if match and len(words) > 1:
            options = dict(
                option.split("=", 1)
                for option in (match[1] or "").split()
                if "=" in option
            )
            yield Entry(
                path,
                number,
                releases(words[:1], words[1:2], architecture),
                set(words[2:]),
                options,
            )


def paragraphs_of(path: str, architecture: str, text: list[str]) -> Iterator[Entry]:
    fields: dict[str, str] = {}
    name, at = "", 0
    for number, line in enumerate([*text, ""], 1):
        if line.startswith("#"):
            continue
        if not line:
            if "uris" in fields:
                uris, suites, components = (
                    fields.pop(field, "").split()
                    for field in ("uris", "suites", "components")
                )
                enabled = fields.pop("enabled", "yes").strip().lower() not in OFF
                options = {
                    FIELDS.get(field, field): value.strip()
                    for field, value in fields.items()
                }
                yield Entry(
                    path,
                    at,
                    releases(uris, suites, architecture),
                    set(components),
                    options,
                    enabled,
                )
            fields, name = {}, ""
        elif (
            line[0] in " \t"
        ):  # also a line of nothing but spaces, which does not end the paragraph
            fields[name] = f"{fields.get(name, '')} {line.strip()}"
        else:
            name, _, value = line.partition(":")
            name = name.strip().lower()
            fields[name] = value
            at = number if name == "uris" else at


def entries_of(path: str, architecture: str) -> list[Entry]:
    """The entries of a file; one that was put aside is read like the file it was."""
    if not Path(path).is_file():  # none, or a link that leads nowhere
        return []
    text = [
        line.rstrip("\r")
        for line in Path(path).read_text(encoding="utf-8", errors="replace").split("\n")
    ]
    return list(
        (paragraphs_of if ".sources" in Path(path).suffixes else lines_of)(
            path, architecture, text
        )
    )


def saved_names(folder: Path) -> list[str]:
    """The names of the files that were put aside, without the ending they got."""
    names = [file.name for file in folder.glob("*.save")]
    return [
        name[: -len(".save")] for name in names if NAME.fullmatch(name[: -len(".save")])
    ]


def can_be_read(entries: list[Entry]) -> bool:
    """apt's rule for the entries of one repository, in the order in which it reads them."""
    for number, entry in enumerate(entries[1:]):
        before = entries[number]
        if any(before.options.get(name) != entry.options.get(name) for name in SAME):
            return False
        if any(
            before.options.get(name, entry.options.get(name)) != entry.options.get(name)
            for name in STICKY
        ):
            return False
    return True


def why_not(entries: list[Entry], same: list[Entry], new: Entry, main: bool) -> str:
    """Why the new entry cannot take the place of a file with these entries; empty when it can."""
    if main:
        return "apt's main file"
    if not all(entry.releases <= new.releases for entry in entries):
        return "the file has entries of others too"
    given: set[str] = set()
    for entry in same:
        given |= entry.components | entry.architectures
    more = sorted(given - new.components - new.architectures - {"all"})
    return f"it also gives {' and '.join(more)}" if more else ""


def find(wanted: dict[str, Any]) -> dict[str, Any]:
    """What the machine has for the repository of the entry that is to be written."""
    path, architecture, lists = (
        wanted["path"],
        wanted["architecture"],
        Path(wanted["lists"]),
    )
    ours = releases(wanted["uris"].split(), wanted["suites"].split(), architecture)
    options = {"signed-by": wanted["key"], "arch": architecture}
    new = Entry(
        path, 1, ours, set(wanted["components"].split()), options, wanted["enabled"]
    )
    folder = Path(wanted["directory"])
    names = {
        str(file)
        for file in (folder.iterdir() if folder.is_dir() else [])
        if NAME.fullmatch(file.name)
    }
    files = [
        wanted["main"],
        *sorted(names | {path}),
    ]  # the order in which apt reads them
    now = {file: entries_of(file, architecture) for file in files}
    after = {**now, path: [new]}
    put_aside: list[str] = []
    left: list[str] = []
    every_architecture = False
    for file, entries in now.items():
        same = [entry for entry in entries if entry.enabled and entry.releases & ours]
        if file == path or not same or not new.enabled:
            continue
        reason = why_not(entries, same, new, main=file == wanted["main"])
        if reason:
            left += [f"{entry.place} ({reason})" for entry in same]
            continue
        after[file] = []
        every_architecture |= any(not entry.architectures for entry in same)
        put_aside.append(file)
        if any(entry.key == new.key for entry in same) and Path(new.key).is_file():
            put_aside.append(new.key)

    def readable(files: dict[str, list[Entry]]) -> bool:
        read = [
            entry for entries in files.values() for entry in entries if entry.enabled
        ]
        return all(
            can_be_read([entry for entry in read if name in entry.releases])
            for name in ours
        )

    saved = [f"{folder / name}.save" for name in sorted(saved_names(folder))]
    earlier = [
        file
        for file in saved
        if file[: -len(".save")] not in put_aside
        and any(
            entry.enabled and entry.releases & ours
            for entry in entries_of(file, architecture)
        )
    ]
    others = (
        [entry for entry in now[path] if not entry.releases <= ours]
        if len(now[path]) > 1
        else []
    )
    has_read = [
        any((lists / f"{name}{end}").exists() for end in ("InRelease", "Release"))
        for name in ours
    ]
    return {
        "put_aside": sorted(set(put_aside)),
        "contradicting": [] if readable(after) else left,
        "foreign": [entry.place for entry in others],
        "earlier": earlier,
        "every_architecture": every_architecture,
        "readable": readable(now),
        "read": not new.enabled or all(has_read),
        "releases": [
            f"{lists}/{name}{end}"
            for name in sorted(ours)
            for end in ("InRelease", "Release", "Release.gpg")
        ],
    }


def main() -> None:
    """Module main function."""
    module = AnsibleModule(
        argument_spec={
            "path": {"type": "path", "required": True},
            "uris": {"type": "str", "required": True},
            "suites": {"type": "str", "required": True},
            "components": {"type": "str", "default": ""},
            "architecture": {"type": "str", "required": True},
            "key": {"type": "path", "required": True, "no_log": False},
            "enabled": {"type": "bool", "default": True},
            "main": {"type": "path", "default": "/etc/apt/sources.list"},
            "directory": {"type": "path", "default": "/etc/apt/sources.list.d"},
            "lists": {"type": "path", "default": "/var/lib/apt/lists"},
        },
        supports_check_mode=True,
    )
    module.exit_json(changed=False, **find(module.params))


if __name__ == "__main__":
    main()
