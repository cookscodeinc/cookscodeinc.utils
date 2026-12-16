# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Protect the reconciled role interfaces from missing defaults and specifications."""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = (
    "egress_proxy",
    "downloader",
    "storage_layout",
    "agent_sandbox",
    "libvirt_guest",
    "cloud_image",
    "libvirt_network",
    "filesystem",
    "disk_image",
    "pxe_windows",
)
TYPES = {
    str: "str",
    bool: "bool",
    int: "int",
    float: "float",
    list: "list",
    dict: "dict",
}


@pytest.mark.parametrize("role_name", ROLES)
def test_role_interface(role_name: str) -> None:
    """Check that every reconciled default is described and has a compatible type."""
    role = ROOT / "roles" / role_name
    defaults = yaml.safe_load((role / "defaults/main.yml").read_text(encoding="utf-8"))
    spec = yaml.safe_load(
        (role / "meta/argument_specs.yml").read_text(encoding="utf-8")
    )
    options = spec["argument_specs"]["main"]["options"]
    readme = (role / "README.md").read_text(encoding="utf-8")
    assert defaults
    assert set(defaults) <= set(options)
    for name, value in defaults.items():
        assert f"`{name}`" in readme
        option = options[name]
        assert option["description"]
        if isinstance(value, str) and "{{" in value:
            continue
        expected = TYPES[type(value)]
        assert option["type"] == expected or (
            expected == "str" and option["type"] == "path"
        )
        if "default" in option:
            assert option["default"] == value


def test_collection_has_runnable_interfaces() -> None:
    """Require every role in this collection to have a populated public interface."""
    for role in (ROOT / "roles").iterdir():
        if not (role / "tasks").is_dir():
            continue
        tasks = yaml.safe_load((role / "tasks/main.yml").read_text(encoding="utf-8"))
        defaults = yaml.safe_load(
            (role / "defaults/main.yml").read_text(encoding="utf-8")
        )
        spec = yaml.safe_load(
            (role / "meta/argument_specs.yml").read_text(encoding="utf-8")
        )
        assert isinstance(tasks, list) and tasks, role.name
        assert isinstance(defaults, dict) and defaults, role.name
        assert isinstance(spec, dict) and spec, role.name
