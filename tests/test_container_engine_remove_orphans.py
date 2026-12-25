# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""container_engine_remove_orphans: what the role asks Docker for with the option off and on. Real Ansible on the role's
real task files; the Compose module and the docker program are stand-ins that record what they are asked. Never skips.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from test_container_engine_docker_superseded import DOCKER, SUDO

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"
COMPOSE_MODULE = """#!/usr/bin/python3
# WANT_JSON
import json, os, sys
args = {k: v for k, v in json.load(open(sys.argv[1])).items() if not k.startswith("_ansible")}
with open(os.environ["FAKE_CALLS"], "a") as calls:
    calls.write(json.dumps(args) + "\\n")
print(json.dumps({"changed": True}))
"""


def run(
    tmp: Path, *, engine: str = "docker", fails: bool = False, **settings: Any
) -> tuple[list[dict[str, Any]], str]:
    """Run the whole role once; returns the calls of the Compose module and Ansible's output."""
    modules = tmp / "coll/ansible_collections/community/docker/plugins/modules"
    modules.mkdir(parents=True)
    (modules / "docker_compose_v2.py").write_text(COMPOSE_MODULE)
    bindir = tmp / "bin"
    bindir.mkdir()
    for name, text in (("sudo", SUDO), ("docker", DOCKER)):
        (bindir / name).write_text(text)
        (bindir / name).chmod(0o755)
    project = tmp / "example-app"
    project.mkdir()
    (project / "compose.yml").write_text("services: {}\n")
    calls = tmp / "calls"
    calls.write_text("")
    values = {
        "ansible_python_interpreter": sys.executable,
        "container_engine_project_src": str(project),
        "container_engine_platform_type": engine,
        **settings,
    }
    play = [
        {
            "hosts": "localhost",
            "gather_facts": False,
            "vars": values,
            "roles": ["container_engine"],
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
        "ANSIBLE_NOCOWS": "1",
        "FAKE_CALLS": str(calls),
        "FAKE_LOG": str(tmp / "log"),
        "FAKE_RECLAIMED": "0B",
    }
    result = subprocess.run(
        [str(PLAYBOOK), "-i", "localhost,", "-c", "local", str(tmp / "play.yml")],
        cwd=tmp,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode != 0) is fails, result.stdout + result.stderr
    return [
        json.loads(line.replace(str(project), "/app"))
        for line in calls.read_text().splitlines()
    ], result.stdout


TODAY = {
    "present": {
        "project_src": "/app",
        "state": "present",
        "pull": "always",
        "recreate": "auto",
        "timeout": 300,
    },
    "absent": {"project_src": "/app", "state": "absent"},
    "teardown": {"project_src": "/app", "state": "absent", "remove_images": "all"},
}


@pytest.mark.parametrize("state", TODAY)
def test_a_role_that_does_not_set_the_option_makes_the_same_call_as_before(
    tmp_path: Path, state: str
) -> None:
    calls, _ = run(tmp_path, container_engine_desired_state=state)
    assert calls == [TODAY[state]]


@pytest.mark.parametrize("state", TODAY)
def test_the_option_removes_containers_of_services_no_longer_in_the_file(
    tmp_path: Path, state: str
) -> None:
    calls, _ = run(
        tmp_path,
        container_engine_desired_state=state,
        container_engine_remove_orphans=True,
    )
    assert calls == [{**TODAY[state], "remove_orphans": True}]


@pytest.mark.parametrize("state", TODAY)
def test_podman_refuses_the_option_and_does_not_ignore_it(
    tmp_path: Path, state: str
) -> None:
    provider = tmp_path / "podman-compose"
    provider.write_text("#!/bin/sh\ntouch " + str(tmp_path / "provider-ran") + "\n")
    provider.chmod(0o755)
    calls, output = run(
        tmp_path,
        engine="podman",
        fails=True,
        container_engine_desired_state=state,
        container_engine_remove_orphans=True,
        container_engine_podman_compose_executable=str(provider),
    )
    assert calls == []
    assert not (tmp_path / "provider-ran").exists()
    assert "container_engine_remove_orphans works with Docker only" in output
