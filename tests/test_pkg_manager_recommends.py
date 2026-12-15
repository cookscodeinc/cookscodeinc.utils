# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""pkg_manager_install_recommends: unset keeps the package manager's setting, true/false reach apt and dnf."""

from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/pkg_manager"
OPTION = "pkg_manager_install_recommends"
EXPRESSION = "{{ pkg_manager_install_recommends if pkg_manager_install_recommends is not none else omit }}"


def load(relative: str) -> Any:
    return yaml.safe_load((ROLE / relative).read_text(encoding="utf-8"))


def repository_task(relative: str, module: str) -> dict:
    return next(
        task[module]
        for task in load(relative)
        if module in task and "name" in task[module]
    )


def test_default_is_unset_and_specified() -> None:
    assert load("defaults/main.yml")[OPTION] is None
    spec = load("meta/argument_specs.yml")["argument_specs"]["main"]["options"][OPTION]
    assert spec["type"] == "bool"
    assert "default" not in spec
    assert f"`{OPTION}`" in (ROLE / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("relative", "module", "parameter"),
    [
        ("tasks/os/debian.yml", "ansible.builtin.apt", "install_recommends"),
        ("tasks/os/redhat.yml", "ansible.builtin.dnf", "install_weak_deps"),
    ],
)
def test_the_option_reaches_the_package_module(
    relative: str, module: str, parameter: str
) -> None:
    assert repository_task(relative, module)[parameter] == EXPRESSION


@pytest.mark.parametrize(
    ("value", "expected"), [(None, "omit"), (True, True), (False, False)]
)
def test_unset_is_omitted_and_booleans_pass_through(
    value: bool | None, expected: object
) -> None:
    template = pytest.importorskip("ansible.template")
    loader = pytest.importorskip("ansible.parsing.dataloader").DataLoader
    trust = getattr(template, "trust_as_template", lambda item: item)
    sentinel = "__omit_place_holder__test"
    templar = template.Templar(
        loader=loader(), variables={OPTION: value, "omit": sentinel}
    )
    result = templar.template(trust(EXPRESSION))
    assert result == (sentinel if expected == "omit" else expected)


def test_other_package_managers_do_not_take_it() -> None:
    for relative in ("tasks/os/archlinux.yml", "tasks/os/default.yml"):
        assert OPTION not in (ROLE / relative).read_text(encoding="utf-8"), relative
