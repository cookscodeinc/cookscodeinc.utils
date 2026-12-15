# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""storage_layout runs end to end against stand-ins: findmnt, df, fuser and sudo are scripts, and ansible.posix.mount
is a recording module, so every decision of the role is exercised without touching the machine's mounts.

Every refusal must change nothing: no mount call, no fstab change. (decided: "This is not something that we
can afford for it to fail on any part of the run".)
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"

FINDMNT = """#!/bin/sh
# findmnt --noheadings --output COLS --mountpoint PATH: answers from $FAKE_MOUNTS (lines "PATH FSROOT").
for last; do :; done
line=$(grep -E "^$last " "$FAKE_MOUNTS" 2>/dev/null | tail -n 1)
[ -n "$line" ] || exit 1
case "$*" in *TARGET,FSROOT*) echo "$line";; *) echo "${line%% *}";; esac
"""
DF = """#!/bin/sh
for last; do :; done
echo "Use% Mounted on"
pcent=$(grep -E "^$last " "$FAKE_DF" | cut -d' ' -f2)
echo "${pcent:-10%} $last"
"""
FUSER = """#!/bin/sh
for last; do :; done
grep -qx "$last" "$FAKE_BUSY" 2>/dev/null && { echo " 1234"; exit 0; }
exit 1
"""
SUDO = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -u|-p) shift 2;; -*) shift;; *) break;; esac
done
exec "$@"
"""
MOUNT_MODULE = '''#!/usr/bin/python
import json, os
from ansible.module_utils.basic import AnsibleModule
spec = {k: {"type": "str"} for k in ("path", "src", "fstype", "opts", "dump", "passno", "state")}
module = AnsibleModule(argument_spec=spec)
with open(os.environ["FAKE_MOUNT_LOG"], "a") as fh:
    fh.write(json.dumps({k: v for k, v in module.params.items() if v is not None}) + "\\n")
module.exit_json(changed=True)
'''


def executable(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def run(tmp: Path, variables: dict[str, Any], mounts: str = "", df: str = "", busy: str = "") -> tuple[int, str, list]:
    bindir = tmp / "bin"
    bindir.mkdir(exist_ok=True)
    for name, text in (("findmnt", FINDMNT), ("df", DF), ("fuser", FUSER), ("sudo", SUDO)):
        executable(bindir / name, text)
    modules = tmp / "coll/ansible_collections/ansible/posix/plugins/modules"
    modules.mkdir(parents=True, exist_ok=True)
    (modules / "mount.py").write_text(MOUNT_MODULE)
    (tmp / "coll/ansible_collections/ansible/posix/galaxy.yml").write_text(
        "namespace: ansible\nname: posix\nversion: 9.9.9\nreadme: README.md\nauthors: [test]\n"
    )
    (tmp / "mounts").write_text(mounts)
    (tmp / "df").write_text(df)
    (tmp / "busy").write_text(busy)
    log = tmp / "mount.log"
    log.write_text("")
    play = [
        {
            "hosts": "localhost",
            "gather_facts": True,
            "vars": variables,
            "tasks": [{"ansible.builtin.include_role": {"name": "storage_layout"}}],
        }
    ]
    (tmp / "play.yml").write_text(yaml.safe_dump(play))
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "ANSIBLE_ROLES_PATH": str(ROOT / "roles"),
        "ANSIBLE_COLLECTIONS_PATH": str(tmp / "coll"),
        "ANSIBLE_BECOME_EXE": str(bindir / "sudo"),
        "ANSIBLE_LOCALHOST_WARNING": "False",
        "ANSIBLE_NOCOLOR": "1",
        "FAKE_MOUNTS": str(tmp / "mounts"),
        "FAKE_DF": str(tmp / "df"),
        "FAKE_BUSY": str(tmp / "busy"),
        "FAKE_MOUNT_LOG": str(log),
    }
    result = subprocess.run(
        [str(PLAYBOOK), "-i", "localhost,", "-c", "local", "-e", "ansible_python_interpreter=" + sys.executable,
         "-e", '{"storage_layout_pkg_names": []}',  # no package install in the test (extra vars beat role vars)
         str(tmp / "play.yml")],
        cwd=tmp, env=env, capture_output=True, text=True, check=False,
    )
    calls = [json.loads(line) for line in log.read_text().splitlines() if line]
    return result.returncode, result.stdout + result.stderr, calls


def layout(tmp: Path, **extra: Any) -> dict[str, Any]:
    backing = tmp / "storage"
    return {"path": str(tmp / "opt"), "source": str(backing / "opt"), "backing": str(backing), **extra}


def test_empty_path_is_bind_mounted_with_its_fstab_line(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code == 0, out
    assert calls == [{
        "path": entry["path"], "src": entry["source"], "fstype": "none", "dump": "0", "passno": "0",
        "opts": f"bind,x-systemd.requires={entry['backing']}", "state": "mounted",
    }]
    assert Path(entry["source"]).is_dir()


def test_an_existing_matching_bind_mount_only_keeps_its_fstab_line(tmp_path: Path) -> None:
    """The owner's hand-made /home line is adopted: no remount, only the fstab line kept."""
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /opt\n"
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=mounts)
    assert code == 0, out
    assert [c["state"] for c in calls] == ["present"]


def test_a_path_with_data_stops_with_the_procedure_and_changes_nothing(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt" / "app.db").write_text("data")
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code != 0
    assert calls == []
    assert "never moves data" in out and ".premove" in out and "Nothing was changed" in out
    assert (tmp_path / "opt" / "app.db").read_text() == "data"


def test_over_existing_mounts_over_data_on_purpose(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    (tmp_path / "opt" / "old").write_text("kept underneath")
    entry = layout(tmp_path, over_existing=True)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=f"{entry['backing']} /\n")
    assert code == 0, out
    assert [c["state"] for c in calls] == ["mounted"]


def test_a_backing_disk_that_is_not_mounted_stops_the_run(tmp_path: Path) -> None:
    (tmp_path / "opt").mkdir()
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts="")
    assert code != 0 and calls == []
    assert "is not a mounted filesystem" in out
    assert not Path(entry["source"]).exists(), "nothing may be created on the disk below an unmounted backing"


def test_a_path_mounted_from_elsewhere_stops_the_run(tmp_path: Path) -> None:
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /somewhere-else\n"
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry]}, mounts=mounts)
    assert code != 0 and calls == []
    assert "not a bind" in out


@pytest.mark.parametrize(
    "bad",
    [
        {"path": "/", "source": "/storage/root", "backing": "/storage"},
        {"path": "/etc", "source": "/storage/etc", "backing": "/storage"},
        {"path": "/opt/", "source": "/storage/opt", "backing": "/storage"},
        {"path": "/opt", "source": "/elsewhere/opt", "backing": "/storage"},
        {"path": "/opt", "source": "/storage/../opt", "backing": "/storage"},
        {"path": "/storage/opt/inner", "source": "/storage/opt", "backing": "/storage"},
    ],
)
def test_unsafe_entries_are_refused_before_anything_runs(tmp_path: Path, bad: dict) -> None:
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [bad]}, mounts="/storage /\n")
    assert code != 0 and calls == []


def test_duplicate_paths_are_refused(tmp_path: Path) -> None:
    entry = layout(tmp_path)
    code, out, calls = run(tmp_path, {"storage_layout_mounts": [entry, entry]}, mounts=f"{entry['backing']} /\n")
    assert code != 0 and calls == []


def test_unmount_refuses_while_the_path_is_in_use(tmp_path: Path) -> None:
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /opt\n"
    code, out, calls = run(tmp_path, {"storage_layout_state": "absent", "storage_layout_mounts": [entry]},
                           mounts=mounts, busy=f"{entry['path']}\n")
    assert code != 0 and calls == []
    assert "is in use" in out


@pytest.mark.parametrize("state", ["absent", "teardown"])
def test_unmount_removes_only_the_fstab_line_and_the_mount_never_the_folder(tmp_path: Path, state: str) -> None:
    entry = layout(tmp_path)
    mounts = f"{entry['backing']} /\n{entry['path']} /opt\n"
    code, out, calls = run(tmp_path, {"storage_layout_state": state, "storage_layout_mounts": [entry]}, mounts=mounts)
    assert code == 0, out
    assert [c["state"] for c in calls] == ["absent_from_fstab", "unmounted"]
    assert "absent" not in [c["state"] for c in calls], "state absent would also delete the mount point folder"


def test_low_free_space_is_reported_and_only_stops_when_asked(tmp_path: Path) -> None:
    watched = {"storage_layout_watch_paths": ["/", "/storage"]}
    code, out, _ = run(tmp_path, watched, df="/ 100%\n/storage 71%\n")
    assert code == 0, out
    assert "Below 15% free: / (100% used)" in out and "/storage" not in out.split("Below 15% free:")[1].split("\n")[0]
    code, out, _ = run(tmp_path, {**watched, "storage_layout_fail_on_low_space": True}, df="/ 90%\n/storage 71%\n")
    assert code != 0 and "Below 15% free: / (90% used)" in out


def test_defaults_hold_no_paths_or_disks() -> None:
    """A host's layout is private and belongs in its host_vars (decided)."""
    defaults = yaml.safe_load((ROOT / "roles/storage_layout/defaults/main.yml").read_text())
    assert defaults["storage_layout_mounts"] == [] and defaults["storage_layout_watch_paths"] == []
    text = (ROOT / "roles/storage_layout/README.md").read_text()
    for private in ("/storage/home", "server1", "md0", "vgsecond"):
        assert private not in text
