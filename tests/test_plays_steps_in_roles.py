# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Steps that plays used to hold, now entry points of general and user."""

from pathlib import Path

import yaml

ROLES = Path(__file__).resolve().parents[1] / "roles"


def load(relative: str) -> object:
    return yaml.safe_load((ROLES / relative).read_text(encoding="utf-8"))


def test_rolling_update_checks_upgrades_reboots_and_checks_again() -> None:
    steps = load("general/tasks/rolling_updates.yml")
    assert [step["name"] for step in steps] == [
        "Verify application service is running before patching",
        "Update APT cache and upgrade all packages (Debian/Ubuntu)",
        "Upgrade all packages via DNF (RHEL/Rocky Linux)",
        "Check if a reboot is required (Debian/Ubuntu)",
        "Check if a reboot is required (RHEL/Rocky Linux)",
        "Reboot the server safely if required",
        "Wait for application service to recover post-reboot",
    ]
    for step in (steps[0], steps[-1]):
        assert step["when"] == "general_rolling_updates_service | length > 0"
    defaults = load("general/defaults/main.yml")
    assert (
        defaults["general_rolling_updates_service"] == ""
        and defaults["general_rolling_updates_hold_packages"] == []
    )


def test_fqdn_line_needs_a_domain_and_gathers_facts_again() -> None:
    steps = load("general/tasks/fqdn_fix.yml")
    line = steps[1]["ansible.builtin.lineinfile"]
    assert line["regexp"] == "^127.0.1.1"
    assert (
        line["line"]
        == "127.0.1.1 {{ ansible_hostname }}.{{ general_fqdn_domain }} {{ ansible_hostname }}"
    )
    assert steps[1]["notify"] == "Re-gather facts"
    assert any(
        handler["name"] == "Re-gather facts"
        for handler in load("general/handlers/main.yml")
    )
    assert load("general/defaults/main.yml")["general_fqdn_domain"] == ""


def test_reserved_names_are_neutral_by_default() -> None:
    defaults = load("user/defaults/main.yml")
    for name in (
        "user_reserved_check_names",
        "user_reserved_names",
        "user_reserved_name_prefixes",
    ):
        assert defaults[name] == []
