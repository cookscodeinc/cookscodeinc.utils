# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""No code that makes, starts, recovers or removes a virtual machine in this collection.

This file is the same in every collection that has it. It reads the roles, playbooks and plugins that Git tracks,
without their comments and guides, and there is no list of exceptions. What counts as code for virtual machines:

- a command, module or role that makes, starts, changes or removes one (MAKES);
- a file or folder that is named for them (NAMED);
- any other use of the programs for them (USES), but not in a collection that installs programs (PACKAGES): there a
  role may install one of them, set it up and ask it something;
- a program, unit or task file that nothing but such code uses, or whose name such code puts together from parts.

The building blocks are roles of cookscodeinc.utils, and the roles of cookscodeinc.pkgs that install a program for
virtual machines and make machines with it (BLOCKS).
Code that runs inside a virtual machine is not meant: it stays in the role it belongs to.
"""

import ast
import io
import re
import shutil
import subprocess
import tokenize
from collections import Counter
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
MAKES = re.compile(r"""(?msx)
    \bvirsh\b.{0,80}?(?<![-\w])(create|define|undefine|start|destroy|shutdown|reboot|reset|suspend|resume|autostart)\b
    | \bvirt-(install|clone|xml|builder|customize|sysprep)\b | \bcloud-localds\b
    | \bqemu-system-\w+\b[^\n]{0,200}?\s-(drive|hda|cdrom|enable-kvm|machine)\b
    | (?i:\bvboxmanage\b.{0,80}?\b(createvm|registervm|modifyvm|startvm|controlvm|clonevm|unregistervm|import)\b)
    | \bvagrant\b["',\s]+(up|reload|provision|halt|destroy)\b | \bVagrantfile\b
    | \bquickemu\b[^\n]{0,80}?--vm\b | ^ExecStart=[^\n]*\bquickemu\b
    | \bcommunity\.(libvirt|general\.(virtualbox|vagrant))\b
    | \bcookscodeinc\.utils\.(libvirt_\w+|cloud_image)\b | \b(name|import_playbook):\s*["']?cookscodeinc\.ai\.\w+
    """)
USES = re.compile(
    r"\bvirsh\b|\bqemu(-\w|:/)|\blibvirt(?!d\.service)|\bcloud-init\b|\bcloudimg\b"
    r"|(?i:\bvboxmanage\b)|\bvagrant\b|\bquickemu\b"
)
NAMED = re.compile(r"(^|[_-])vms?([_.-]|$)|^Vagrantfile")
BLOCKS = {
    "utils": re.compile(r"libvirt_\w+|cloud_image"),
    "pkgs": re.compile(r"vagrant|quickemu|virtualbox"),
}
PACKAGES = {"pkgs", "source", "flatpak", "snap"}
# A role's folders that name a file without using it.
SETTINGS = {"defaults", "vars", "meta"}


def code(path: Path) -> str:
    """The file without comments; a Python file also without its docstrings. Guides and what is no text are empty."""
    if path.suffix in {".md", ".svg", ".pyc"} or "docs" in path.parts:
        return ""
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return ""
    if path.suffix != ".py":
        # A first line "#!" names the program that runs the file.
        return re.sub(r"(?m)(^|\s)#(?!!).*$", "", re.sub(r"(?s)\{#.*?#\}", "", text))
    lines = text.splitlines()
    for token in reversed(list(tokenize.generate_tokens(io.StringIO(text).readline))):
        if token.type == tokenize.COMMENT:
            row = token.start[0] - 1
            lines[row] = lines[row][: token.start[1]]
    for node in ast.walk(ast.parse(text)):
        if (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            for row in range(node.lineno - 1, node.end_lineno or node.lineno):
                lines[row] = ""
    return "\n".join(lines)


def names(path: str) -> set[str]:
    """How other files name this one: its path below tasks, files or templates, with and without .j2."""
    below = re.sub(r"^roles/[^/]+/(tasks|files|templates)/", "", path)
    return set() if below == path else {below, below.removesuffix(".j2")}


def composed(path: str, text: str) -> bool:
    """The text puts this file's name together after its first dot: 'app/unit.' ~ kind, or app/unit.{{ kind }}."""
    stem = min(names(path), key=len, default="").partition(".")[0]
    return bool(stem and re.search(re.escape(stem) + r"""\.(["']\s*~|\{\{)""", text))


def reason(path: str, text: str, collection: str) -> str:
    """Why this file alone is code for virtual machines; empty when it is not."""
    for part in path.split("/")[1:]:
        if NAMED.search(part):
            return f"is named for them: {part}"
    match = MAKES.search(text)
    if not match and collection not in PACKAGES:
        match = USES.search(text)
    return f"uses {' '.join(match.group(0).split())}" if match else ""


def tracked(root: Path) -> list[str]:
    """What Git tracks below roles, playbooks and plugins. Without such a list nothing is checked, so that fails."""
    git = ["git", "-c", "safe.directory=*", "ls-files", "-z", "--"]
    run = subprocess.run(
        [*git, "roles", "playbooks", "plugins"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    listed = [path for path in run.stdout.split("\0") if path]
    assert run.returncode == 0 and listed, f"Git lists no files in {root}: {run.stderr}"
    return sorted(listed)


def found(root: Path) -> dict[str, str]:
    """Every file with code for virtual machines, with the reason."""
    galaxy = yaml.safe_load((root / "galaxy.yml").read_text(encoding="utf-8"))
    block = BLOCKS.get(galaxy["name"])
    texts: dict[str, str] = {}
    for path in tracked(root):
        top, inside = path.split("/")[:2]
        own_block = block and top == "roles" and block.fullmatch(inside)
        if (root / path).is_file() and not own_block:
            texts[path] = code(root / path)
    hits = {
        path: why
        for path, text in texts.items()
        if (why := reason(path, text, galaxy["name"]))
    }
    users: dict[str, set[str]] = {}
    for role in {path.split("/")[1] for path in hits if path.startswith("roles/")}:
        near = [p for p in texts if p.startswith((f"roles/{role}/", "playbooks/"))]
        count = Counter(Path(path).name for path in near)
        for path in near:
            mine = names(path)
            if mine and count[Path(path).name] == 1:
                mine.add(Path(path).name.removesuffix(".j2"))
            users[path] = {
                other
                for other in near
                if other != path
                and SETTINGS.isdisjoint(other.split("/"))
                and any(name in texts[other] for name in mine)
            }
    while only := {
        path
        for path, by in users.items()
        if path not in hits and by and by <= hits.keys()
    }:
        hits |= {path: f"is used only by {min(users[path])}" for path in only}
    for path in users.keys() - hits.keys():
        by = sorted(hit for hit in hits if composed(path, texts[hit]))
        if by:
            hits[path] = f"is a name that {by[0]} puts together"
    return hits


def test_no_code_for_virtual_machines() -> None:
    hits = found(ROOT)
    assert not hits, (
        "Code that makes, starts, recovers or removes a virtual machine belongs in cookscodeinc.ai, and the settings of "
        "one in the configuration of the site that has it. Move it there:\n"
        + "\n".join(f"  {path}: {why}" for path, why in sorted(hits.items()))
    )


def planted(tmp_path: Path, collection: str, files: dict[str, str]) -> set[str]:
    root = tmp_path / collection
    shutil.rmtree(root, ignore_errors=True)
    for path, text in {"galaxy.yml": f"name: {collection}\n", **files}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    for command in (["init", "-q"], ["add", "--all", "--force"]):
        subprocess.run(["git", *command], cwd=root, check=True)
    return set(found(root))


COMMAND = "- ansible.builtin.command: "
START = COMMAND + '{argv: ["virsh", "-c", "qemu:///system", "start", "example"]}\n'
MAIN = "roles/app/tasks/main.yml"


def test_the_check_finds_what_is_planted_in_every_collection(tmp_path: Path) -> None:
    files = [
        (MAIN, START),
        (MAIN, COMMAND + "/usr/bin/virsh define example.xml\n"),
        (MAIN, COMMAND + "virt-install --name example\n"),
        (MAIN, COMMAND + "VBoxManage createvm --name example --register\n"),
        (MAIN, COMMAND + '{argv: ["VBoxManage", "startvm", "example"]}\n'),
        (MAIN, COMMAND + "{cmd: vagrant up --provider virtualbox}\n"),
        (MAIN, COMMAND + '{argv: ["vagrant", "up"]}\n'),
        (MAIN, COMMAND + "quickemu --vm example.conf\n"),
        (MAIN, "- community.libvirt.virt: {name: example, state: running}\n"),
        (MAIN, "- community.general.virtualbox: {name: example}\n"),
        (MAIN, "- include_role: {name: cookscodeinc.utils.libvirt_guest}\n"),
        (MAIN, "- include_role: {name: cookscodeinc.ai.example}\n"),
        ("playbooks/example.yml", START),
        ("roles/app/files/run.py", 'import os\nos.system("virsh start example")\n'),
        ("roles/app/files/example.conf", "#!/usr/bin/quickemu --vm\n"),
        ("roles/app/templates/example.service.j2", "ExecStart=/usr/bin/quickemu x\n"),
        ("roles/app/templates/Vagrantfile.j2", "Vagrant.configure(2)\n"),
        ("roles/app/tasks/configure/vms/create.yml", "- debug:\n"),
        ("roles/app/tasks/configure/vm.yml", "- debug:\n"),
    ]
    for collection in ("docker", "utils", *sorted(PACKAGES)):
        for path, text in files:
            assert planted(tmp_path, collection, {path: text}) == {path}, text


def test_only_tracked_files_count_and_no_list_is_a_failure(tmp_path: Path) -> None:
    assert planted(tmp_path, "docker", {MAIN: "- debug:\n"}) == set()
    (tmp_path / "docker" / "roles/app/tasks/made.yml").write_text(START)
    assert found(tmp_path / "docker") == {}
    (tmp_path / "empty").mkdir()
    subprocess.run(["git", "init", "-q"], cwd=tmp_path / "empty", check=True)
    with pytest.raises(AssertionError, match="Git lists no files"):
        tracked(tmp_path / "empty")


def test_the_check_finds_what_only_such_code_uses(tmp_path: Path) -> None:
    host, helper = "roles/app/tasks/host.yml", "roles/app/files/helper.py"
    copy = "- ansible.builtin.copy: {src: helper.py}\n"
    files = {host: START + copy, helper: "print(1)\n"}
    assert planted(tmp_path, "docker", files) == {host, helper}
    assert planted(tmp_path, "docker", files | {MAIN: copy}) == {host}
    unit = "roles/app/templates/app/door.socket.j2"
    for name in ("'app/door.' ~ item ~ '.j2'", '"app/door.{{ item }}.j2"'):
        files = {host: START + f"- template: {{src: {name}}}\n", unit: "[Socket]\n"}
        assert planted(tmp_path, "docker", files) == {host, unit}
    named = "roles/app/defaults/main.yml"
    files = {named: "a: qemu:///system\nb: helper.py\n", helper: "print(1)\n"}
    assert planted(tmp_path, "docker", files) == {named}


def test_the_check_passes_what_is_no_such_code(tmp_path: Path) -> None:
    inside = '{argv: ["systemd-detect-virt", "--vm"]}\n  failed_when: out not in ["kvm", "qemu"]\n'
    files = {
        MAIN: "# virsh start is never called here\n" + COMMAND + inside,
        "roles/app/files/run.py": '"""Never virsh start."""\nprint(1)  # virsh\n',
        "roles/app/templates/app.service.j2": "[Unit]\nAfter=libvirtd.service\n",
        "roles/app/README.md": "virsh start example\n",
    }
    for collection in ("docker", "utils", *sorted(PACKAGES)):
        assert planted(tmp_path, collection, files) == set()
    # The building blocks, in their own collection and nowhere else.
    for role in ("libvirt_guest", "cloud_image"):
        block = {f"roles/{role}/tasks/main.yml": START}
        assert planted(tmp_path, "utils", block) == set()
        assert planted(tmp_path, "docker", block) == set(block)
    making = {
        "roles/vagrant/templates/Vagrantfile.j2": "Vagrant.configure(2)\n",
        "roles/vagrant/tasks/configure/vms/create.yml": COMMAND + "vagrant up\n",
        "roles/quickemu/tasks/configure/vm.yml": "- debug:\n",
        "roles/virtualbox/tasks/main.yml": COMMAND + "VBoxManage startvm x\n",
    }
    assert planted(tmp_path, "pkgs", making) == set()
    assert planted(tmp_path, "docker", making) == set(making)
    # Installing the programs, setting them up and asking them something, where programs are installed.
    install = {
        "roles/libvirt/vars/main.yml": "a: [libvirt-daemon-system, qemu-kvm, qemu-system-x86, virtinst]\n",
        "roles/virtualbox/tasks/main.yml": COMMAND + "VBoxManage extpack install x\n",
        "roles/vagrant/tasks/main.yml": COMMAND + "vagrant plugin install example\n",
        "roles/quickemu/tasks/main.yml": COMMAND + "quickget windows 11\n",
        "playbooks/quickemu.yml": "- include_role: {name: cookscodeinc.pkgs.quickemu}\n",
    }
    for collection in sorted(PACKAGES):
        assert planted(tmp_path, collection, install) == set()
