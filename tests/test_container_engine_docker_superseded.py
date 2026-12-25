# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""container_engine removes only its own project's dangling images after a Docker deploy (card 906), run against a
recording docker stand-in. Never skips."""

import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"
SUDO = """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in -u|-p) shift 2;; -*) shift;; *) break;; esac
done
exec "$@"
"""
DOCKER = """#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$1 $2" in
  "compose --project-directory"|"compose config") echo '{"name": "desktop_commander", "services": {}}';;
  "image prune") echo "Total reclaimed space: $FAKE_RECLAIMED";;
esac
"""


def run(tmp: Path, reclaimed: str = "1.2GB") -> tuple[str, list[str]]:
    bindir = tmp / "bin"
    bindir.mkdir()
    for name, text in (("sudo", SUDO), ("docker", DOCKER)):
        (bindir / name).write_text(text)
        (bindir / name).chmod(0o755)
    project = tmp / "opt" / "desktop_commander"
    project.mkdir(parents=True)
    (project / "compose.yml").write_text("services: {}\n")
    log = tmp / "log"
    log.write_text("")
    play = [
        {
            "hosts": "localhost",
            "gather_facts": False,
            "tasks": [
                {
                    "ansible.builtin.include_role": {
                        "name": "container_engine",
                        "tasks_from": "engines/docker_superseded",
                    }
                }
            ],
        }
    ]
    (tmp / "play.yml").write_text(yaml.safe_dump(play))
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "ANSIBLE_ROLES_PATH": str(ROOT / "roles"),
        "ANSIBLE_BECOME_EXE": str(bindir / "sudo"),
        "ANSIBLE_LOCALHOST_WARNING": "False",
        "ANSIBLE_NOCOLOR": "1",
        "FAKE_LOG": str(log),
        "FAKE_RECLAIMED": reclaimed,
    }
    result = subprocess.run(
        [
            str(PLAYBOOK),
            "-i",
            "localhost,",
            "-c",
            "local",
            "-e",
            "ansible_python_interpreter=" + sys.executable,
            "-e",
            yaml.safe_dump(
                {"container_engine_project_src": str(project)}, default_flow_style=True
            ).strip(),
            str(tmp / "play.yml"),
        ],
        cwd=tmp,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout, log.read_text().splitlines()


def test_only_the_projects_dangling_images_are_pruned(tmp_path: Path) -> None:
    out, log = run(tmp_path)
    prunes = [line for line in log if line.startswith("docker image prune")]
    assert prunes == [
        "docker image prune --force --filter label=com.docker.compose.project=desktop_commander"
    ]
    assert "--all" not in prunes[0]  # dangling only: tagged images are never removed
    assert "changed=1" in out


def test_nothing_to_prune_reports_no_change(tmp_path: Path) -> None:
    out, _ = run(tmp_path, reclaimed="0B")
    assert "changed=0" in out
