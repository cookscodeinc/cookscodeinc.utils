# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""container_engine leaves running containers alone, and makes them new when what they start with changed.

Real Ansible runs the role's real task files again and again on one machine. The Compose module and the docker program
are stand-ins that behave like Compose: a container is new when its settings, its env_file or its image changed or when
that is forced, and Compose says nothing about the content of mounted files. A build gives another image at every run
unless Docker is told to leave out the note with the time of the build. Never skips.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from test_container_engine_docker_superseded import SUDO

ROOT = Path(__file__).resolve().parents[1]
PLAYBOOK = Path(sys.executable).parent / "ansible-playbook"

# What both stand-ins share: the Compose file as Compose understands it.
COMPOSE = """
import hashlib, json, os, sys
from pathlib import Path
import yaml

def settings(project):
    base = Path(project)
    model = yaml.safe_load((base / "compose.yml").read_text())
    place = lambda source: str(base / source) if source.startswith("./") else source
    for service in model["services"].values():
        volumes = []
        for volume in service.get("volumes", []):
            if isinstance(volume, str):
                source, target, *mode = volume.split(":")
                kind = "bind" if source[0] in "./" else "volume"
                volume = {"type": kind, "source": place(source), "target": target}
                if "ro" in mode:
                    volume["read_only"] = True
            volumes.append(volume)
        if volumes:
            service["volumes"] = volumes
        for name in service.pop("env_file", []):
            service["environment"] = [service.get("environment"), Path(place(name)).read_text()]
    for kind in ("configs", "secrets"):
        for entry in model.get(kind, {}).values():
            entry["file"] = place(entry["file"])
    return {"name": base.name, **model}
"""
MODULE = f"#!{sys.executable}\n# WANT_JSON\n" + COMPOSE + """
given = json.load(open(sys.argv[1]))
machine = Path(os.environ["FAKE_MACHINE"])
state = json.loads(machine.read_text())
before = json.dumps(state["containers"])
if given["state"] == "absent":
    state["containers"] = {}
elif state.get("fails"):
    print(json.dumps({"failed": True, "msg": "the stand-in does not start"}))
    sys.exit(0)
else:
    for name, service in settings(given["project_src"])["services"].items():
        if "build" in service:
            state["builds"] += 1
            note = "" if os.environ.get("BUILDX_NO_DEFAULT_ATTESTATIONS") == "1" else str(state["builds"])
            context = Path(given["project_src"]) / service["build"]
            state["images"][service["image"]] = (context / "Dockerfile").read_text() + note
        wanted = [json.dumps(service, sort_keys=True), state["images"].get(service["image"], "first")]
        running = state["containers"].get(name)
        if running is None or running["made_from"] != wanted or given["recreate"] == "always":
            state["clock"] += 1
            state["containers"][name] = {"made_from": wanted, "started": state["clock"]}
if not given.get("_ansible_check_mode"):
    machine.write_text(json.dumps(state))
print(json.dumps({"changed": json.dumps(state["containers"]) != before}))
"""
DOCKER = f"#!{sys.executable}\n" + COMPOSE + """
if sys.argv[1:3] == ["image", "prune"]:
    print("Total reclaimed space: 0B")
elif "config" in sys.argv:
    print(json.dumps(settings(os.getcwd() if "--project-directory" not in sys.argv else sys.argv[3])))
else:
    sys.exit("stand-in: " + " ".join(sys.argv[1:]))
"""
FILES = {
    "app.conf": "single file",
    "tls/server.crt": "first certificate",
    "data/config.yml": "the role's",
    "data/notes": "written by the application",
    "run/app.sock": "changes all the time",
    "live.conf": "mounted for writing",
    "token": "a secret",
    ".env": "KEY=1",
}
STACK = {
    "services": {
        "app": {
            "image": "example/app:1",
            "env_file": ["./.env"],
            "volumes": [
                "./app.conf:/etc/app.conf:ro",
                "./data:/data",
                "./run:/run/app:ro",
                "./live.conf:/etc/live.conf",
                "named:/var/lib/app",
            ],
            "secrets": ["token"],
        },
        "proxy": {"image": "example/proxy:1", "volumes": ["./tls:/etc/tls:ro"]},
    },
    "secrets": {"token": {"file": "./token"}},
}


class Machine:
    """One machine with one stack; every run() is one more run of the role."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.project = tmp / "example-app"
        for name, text in FILES.items():
            (self.project / name).parent.mkdir(parents=True, exist_ok=True)
            (self.project / name).write_text(text)
        self.compose(STACK)
        modules = tmp / "coll/ansible_collections/community/docker/plugins/modules"
        modules.mkdir(parents=True)
        (modules / "docker_compose_v2.py").write_text(MODULE)
        (tmp / "bin").mkdir()
        for name, text in (("sudo", SUDO), ("docker", DOCKER)):
            (tmp / "bin" / name).write_text(text)
            (tmp / "bin" / name).chmod(0o755)
        self.state = tmp / "machine.json"
        self.state.write_text(
            json.dumps({"containers": {}, "images": {}, "clock": 0, "builds": 0})
        )
        self.paths = [
            str(self.project / "tls/server.crt"),
            str(self.project / "data/config.yml"),
        ]

    def compose(self, stack: dict[str, Any]) -> None:
        (self.project / "compose.yml").write_text(yaml.safe_dump(stack))

    def set(self, **values: Any) -> None:
        self.state.write_text(json.dumps(json.loads(self.state.read_text()) | values))

    def started(self) -> dict[str, int]:
        return {
            name: c["started"]
            for name, c in json.loads(self.state.read_text())["containers"].items()
        }

    def run(
        self, *options: str, fails: bool = False, **settings: Any
    ) -> tuple[bool, str]:
        """Whether anything was reported as changed, and Ansible's output."""
        values = {
            "ansible_python_interpreter": sys.executable,
            "container_engine_project_src": str(self.project),
            "container_engine_config_paths": self.paths,
            **settings,
        }
        # The role gives its file to root; here the account that runs the test stands for root.
        role = self.tmp / "roles/container_engine"
        if not role.exists():
            role.parent.mkdir()
            subprocess.run(
                ["cp", "-r", str(ROOT / "roles/container_engine"), str(role)],
                check=True,
            )
            engine = role / "tasks/engines/docker.yml"
            text = engine.read_text()
            assert text.count('    owner: "root"\n    group: "root"\n') == 1
            engine.write_text(
                text.replace('    owner: "root"\n    group: "root"\n', "")
            )
        play = [
            {
                "hosts": "localhost",
                "gather_facts": False,
                "vars": values,
                "roles": ["container_engine"],
            }
        ]
        (self.tmp / "play.yml").write_text(yaml.safe_dump(play))
        env = {
            **os.environ,
            "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
            "ANSIBLE_ROLES_PATH": str(role.parent),
            "ANSIBLE_COLLECTIONS_PATH": str(self.tmp / "coll"),
            "ANSIBLE_BECOME_EXE": str(self.tmp / "bin/sudo"),
            "ANSIBLE_LOCALHOST_WARNING": "False",
            "ANSIBLE_NOCOLOR": "1",
            "ANSIBLE_NOCOWS": "1",
            "FAKE_MACHINE": str(self.state),
        }
        result = subprocess.run(
            [
                str(PLAYBOOK),
                "-i",
                "localhost,",
                "-c",
                "local",
                str(self.tmp / "play.yml"),
                *options,
            ],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        output = result.stdout + result.stderr
        assert (result.returncode != 0) is fails, output
        return "changed=0 " not in output, output


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    found = Machine(tmp_path)
    assert found.run()[0] and found.started() == {"app": 1, "proxy": 2}
    return found


def test_a_second_run_changes_nothing_and_the_containers_stay(machine: Machine) -> None:
    for _ in range(2):
        changed, output = machine.run()
        assert not changed, output
    assert machine.started() == {"app": 1, "proxy": 2}


@pytest.mark.parametrize(
    "name", ["app.conf", "token", "tls/server.crt", "data/config.yml"]
)
def test_a_changed_configuration_file_makes_the_containers_new_once(
    machine: Machine, name: str
) -> None:
    (machine.project / name).write_text("changed")
    assert machine.run()[0] and machine.started() == {"app": 3, "proxy": 4}
    assert not machine.run()[0] and machine.started() == {"app": 3, "proxy": 4}


@pytest.mark.parametrize("name", ["data/notes", "run/app.sock", "live.conf"])
def test_what_the_application_writes_changes_nothing(
    machine: Machine, name: str
) -> None:
    (machine.project / name).write_text("changed")
    assert not machine.run()[0] and machine.started() == {"app": 1, "proxy": 2}


def test_the_same_content_written_again_changes_nothing(machine: Machine) -> None:
    for name in ("app.conf", "tls/server.crt"):
        path = machine.project / name
        path.rename(path.with_suffix(".old"))
        path.write_text(FILES[name])
        path.chmod(0o600)
        os.utime(path, (1, 1))
    assert not machine.run()[0] and machine.started() == {"app": 1, "proxy": 2}


def test_compose_itself_finds_a_changed_setting_env_file_and_image(
    machine: Machine,
) -> None:
    (machine.project / ".env").write_text("KEY=2")
    assert machine.run()[0] and machine.started() == {"app": 3, "proxy": 2}
    machine.set(images={"example/proxy:1": "second"})
    assert machine.run()[0] and machine.started() == {"app": 3, "proxy": 4}
    stack = json.loads(json.dumps(STACK))
    stack["services"]["app"]["environment"] = {"MODE": "new"}
    machine.compose(stack)
    assert machine.run()[0] and machine.started() == {"app": 5, "proxy": 4}


def test_a_container_from_a_dockerfile_is_made_new_only_for_a_changed_one(
    machine: Machine,
) -> None:
    dockerfile = machine.project / "build/Dockerfile"
    dockerfile.parent.mkdir()
    dockerfile.write_text("FROM example/base:1\n")
    stack = json.loads(json.dumps(STACK))
    stack["services"]["built"] = {"image": "example-built:local", "build": "./build"}
    machine.compose(stack)
    assert machine.run()[0]
    assert machine.started() == {"app": 1, "proxy": 2, "built": 3}
    assert not machine.run()[0]
    dockerfile.write_text("FROM example/base:2\n")
    assert machine.run()[0]
    assert not machine.run()[0]
    assert machine.started() == {"app": 1, "proxy": 2, "built": 4}


def test_a_broken_compose_file_is_reported_by_the_start_itself(
    machine: Machine,
) -> None:
    (machine.project / "compose.yml").write_text("services: [")
    _, output = machine.run(fails=True)
    assert "TASK [container_engine : Initialize service execution stack" in output
    assert "yaml" in output and "censored" not in output.split("Initialize service")[1]
    assert machine.started() == {"app": 1, "proxy": 2}


def test_a_start_that_failed_is_made_good_by_the_next_run(machine: Machine) -> None:
    (machine.project / "tls/server.crt").write_text("second certificate")
    machine.set(fails=True)
    machine.run(fails=True)
    machine.set(fails=False)
    assert machine.run()[0] and machine.started() == {"app": 3, "proxy": 4}


def test_a_dry_run_says_what_would_happen_and_does_nothing(machine: Machine) -> None:
    assert not machine.run("--check")[0]
    (machine.project / "app.conf").write_text("changed")
    assert machine.run("--check")[0] and machine.started() == {"app": 1, "proxy": 2}
    assert machine.run()[0] and machine.started() == {"app": 3, "proxy": 4}


def test_a_stack_from_before_this_version_is_made_new_once(machine: Machine) -> None:
    (machine.project / ".container-engine-configuration").unlink()
    assert machine.run()[0] and machine.started() == {"app": 3, "proxy": 4}
    assert not machine.run()[0]


def test_a_stack_that_has_no_such_files_any_more_is_left_alone(
    machine: Machine,
) -> None:
    machine.paths = []
    machine.compose(
        {
            "services": {
                "db": {"image": "example/db:1", "volumes": ["named:/var/lib/db"]}
            }
        }
    )
    machine.run()
    before = machine.started()
    assert not machine.run()[0] and machine.started() == before
    assert not (machine.project / ".container-engine-configuration").exists()


@pytest.mark.parametrize("state", ["absent", "teardown"])
def test_removed_containers_leave_no_checksum(machine: Machine, state: str) -> None:
    kept = machine.project / ".container-engine-configuration"
    assert (
        kept.stat().st_mode & 0o777 == 0o600 and "certificate" not in kept.read_text()
    )
    machine.run(container_engine_desired_state=state)
    assert machine.started() == {} and not kept.exists()
    kept.write_text("from before")
    (machine.project / "compose.yml").unlink()
    machine.run(container_engine_desired_state=state)
    assert not kept.exists()


def test_a_folder_is_refused_and_a_missing_file_is_not(machine: Machine) -> None:
    machine.paths = [str(machine.project / "tls")]
    _, output = machine.run(fails=True)
    assert (
        "container_engine_config_paths takes files. These are folders" in output
        and str(machine.project / "tls") in output
    )
    assert machine.started() == {"app": 1, "proxy": 2}
    machine.paths = [str(machine.project / "tls/not-there.crt")]
    machine.run()
    machine.run()
    before = machine.started()
    (machine.project / "tls/not-there.crt").write_text("here now")
    assert machine.run()[0] and machine.started() != before
