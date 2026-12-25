# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""container_engine with --check before the first installation, when nothing has written the Compose file yet.

Real Ansible on the role's real task files, with the stand-ins of test_container_engine_remove_orphans.py.
"""

from pathlib import Path

import pytest

from test_container_engine_remove_orphans import TODAY, run

ENGINES = ("docker", "podman")
SAYS = "A real run starts the stack here"


@pytest.mark.parametrize("engine", ENGINES)
def test_the_first_dry_run_says_that_a_real_run_starts_the_stack(
    tmp_path: Path, engine: str
) -> None:
    calls, output = run(tmp_path, "--check", engine=engine, there=False)
    assert calls == []
    assert " changed=1 " in output and SAYS in " ".join(output.split())


def test_a_dry_run_with_the_file_asks_docker_compose(tmp_path: Path) -> None:
    calls, output = run(tmp_path, "--check")
    assert calls == [TODAY["present"]]
    assert SAYS not in " ".join(output.split())


def test_a_real_run_without_the_file_still_asks_docker_compose(tmp_path: Path) -> None:
    """And that fails: the real module wants the folder."""
    calls, output = run(tmp_path, there=False)
    assert calls == [TODAY["present"]]
    assert SAYS not in " ".join(output.split())


def test_a_real_run_without_the_file_fails_with_podman(tmp_path: Path) -> None:
    _, output = run(tmp_path, engine="podman", there=False, fails=True)
    assert "requires an existing compose.yml file" in output


@pytest.mark.parametrize("engine", ENGINES)
def test_a_dry_run_of_a_removal_without_the_file_changes_nothing(
    tmp_path: Path, engine: str
) -> None:
    calls, output = run(
        tmp_path,
        "--check",
        engine=engine,
        there=False,
        container_engine_desired_state="absent",
    )
    assert calls == [] and " changed=0 " in output
