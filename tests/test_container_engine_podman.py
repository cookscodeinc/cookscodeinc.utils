# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise Podman lifecycle with an inert provider, without a container engine."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/container_engine"


@pytest.mark.parametrize(
    "case",
    [
        ("present", True, True, False, True, False, ["pull", "up"], True),
        ("present", False, True, False, True, False, ["up"], True),
        ("absent", True, True, False, True, False, ["down"], True),
        ("teardown", True, True, False, True, False, ["down"], True),
        ("absent", True, False, False, True, False, [], True),
        ("teardown", True, False, False, True, False, [], True),
        ("present", True, False, False, True, False, [], False),
        ("present", True, True, True, True, False, [], True),
        ("present", True, True, False, False, False, [], True),
        ("present", True, True, False, True, True, ["pull"], False),
    ],
)
def test_podman_lifecycle(
    tmp_path: Path,
    case: tuple[str, bool, bool, bool, bool, bool, list[str], bool],
) -> None:
    """Test exact argument order, project scope and stop-on-error behavior."""
    state, pull, exists, check, trigger, fail_pull, commands, success = case
    cli = shutil.which("ansible-playbook")
    if cli is None:
        pytest.skip("Ansible CLI not installed")
    roles = tmp_path / "roles"
    roles.mkdir()
    shutil.copytree(ROLE, roles / "container_engine")
    project = tmp_path / "project with spaces"
    project.mkdir()
    compose = project / "compose.yml"
    if exists:
        compose.write_text("services: {}\n")
    log = tmp_path / "calls.jsonl"
    provider = tmp_path / "fixture provider"
    provider.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        f"with open({str(log)!r}, 'a') as stream:\n"
        "    stream.write(json.dumps([os.getcwd(), *sys.argv[1:]])+'\\n')\n"
        f"sys.exit(3 if {fail_pull!r} and sys.argv[-1] == 'pull' else 0)\n"
    )
    provider.chmod(0o700)
    playbook = tmp_path / "test.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "roles": [{"role": "container_engine"}],
                }
            ]
        )
    )
    values = {
        "container_engine_project_src": str(project),
        "container_engine_platform_type": "podman",
        "container_engine_desired_state": state,
        "container_engine_pull_images": pull,
        "container_engine_trigger_condition": trigger,
        "container_engine_podman_compose_executable": str(provider),
    }
    args = [cli, "-i", "localhost,", str(playbook), "-e", json.dumps(values)]
    if check:
        args.append("--check")
    result = subprocess.run(
        args,
        cwd=tmp_path,
        env={**os.environ, "ANSIBLE_NOCOWS": "1", "ANSIBLE_ROLES_PATH": str(roles)},
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert (result.returncode == 0) == success, result.stdout + result.stderr
    actual = (
        [json.loads(line) for line in log.read_text().splitlines()]
        if log.exists()
        else []
    )
    expected = [
        [str(project), "-f", str(compose), cmd, *(["-d"] if cmd == "up" else [])]
        for cmd in commands
    ]
    assert actual == expected


def test_podman_module_dependency_removed() -> None:
    metadata = yaml.safe_load((ROLE / "meta/main.yml").read_text())
    assert "containers.podman" not in metadata["collections"]
    assert "community.docker" in metadata["collections"]
    assert (
        "containers.podman.podman_compose"
        not in (ROLE / "tasks/engines/podman.yml").read_text()
    )
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    options = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text())[
        "argument_specs"
    ]["main"]["options"]
    variable = "container_engine_podman_compose_executable"
    assert defaults[variable] == options[variable]["default"]
    assert variable in (ROLE / "README.md").read_text()
