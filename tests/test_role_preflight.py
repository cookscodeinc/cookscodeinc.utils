# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guard the owner's preflight standard (2026-12-16; the same rule as cookscodeinc.pkgs tests/test_role_pattern.py).

The checks that guard every state live in tasks/preflight/. Its main.yml includes numbered steps (01_, 02_, ...);
when the role has a <role>_state option, 01_state.yml comes first and checks it, then the role's own input checks
follow (02_inputs.yml, ...). tasks/main.yml includes preflight/main.yml, with no when, before every state include, so
a wrong input stops every state before anything changes. A step that only matters for some states carries its own
when inside preflight/main.yml. Preflight is not a configure step: nothing named 00_validate lives under
tasks/configure (no exception).

Roles written before this check that do not follow it yet are listed in tests/data/role_preflight_exceptions.txt, one
"role: rule" per line. That list only shrinks: never add a line; give the role its tasks/preflight instead.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ROLES = ROOT / "roles"
LISTED = ROOT / "tests/data/role_preflight_exceptions.txt"
INCLUDES = (
    "ansible.builtin.include_tasks",
    "ansible.builtin.import_tasks",
    "include_tasks",
    "import_tasks",
)
STEP = re.compile(r"^0[1-9]_[a-z0-9_]+\.yml$")


def roles() -> list[Path]:
    return sorted(role for role in ROLES.iterdir() if (role / "tasks/main.yml").is_file())


def load(path: Path) -> object:
    return yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None


def included(task: object) -> str | None:
    """The file a top-level task includes (include_tasks or import_tasks, plain or with file:)."""
    if not isinstance(task, dict):
        return None
    for key in INCLUDES:
        value = task.get(key)
        if isinstance(value, dict):
            value = value.get("file")
        if isinstance(value, str):
            return value
    return None


def has_state(role: Path) -> bool:
    spec = load(role / "meta/argument_specs.yml") or {}
    options = spec.get("argument_specs", {}).get("main", {}).get("options", {}) or {}
    defaults = load(role / "defaults/main.yml") or {}
    return f"{role.name}_state" in options or f"{role.name}_state" in defaults


def problems(role: Path) -> set[str]:
    name = role.name
    if not (role / "tasks/preflight/main.yml").is_file():
        return {f"{name}: no tasks/preflight"}
    found: set[str] = set()
    steps = [included(task) for task in load(role / "tasks/preflight/main.yml") or []]
    if (
        not steps
        or (has_state(role) and steps[0] != "01_state.yml")
        or not all(step and STEP.match(step) for step in steps)
        or steps != sorted(steps)
        or not all((role / "tasks/preflight" / step).is_file() for step in steps if step)
    ):
        found.add(f"{name}: tasks/preflight steps are not numbered (01_state.yml first)")
    tasks = load(role / "tasks/main.yml") or []
    files = [included(task) for task in tasks]
    states = [i for i, file in enumerate(files) if file and file.startswith("state/")]
    if "preflight/main.yml" not in files:
        found.add(f"{name}: tasks/main.yml does not include preflight/main.yml")
    else:
        at = files.index("preflight/main.yml")
        if "when" in tasks[at] or (states and at > min(states)):
            found.add(f"{name}: preflight/main.yml is not run before every state")
    return found


def broken() -> set[str]:
    found: set[str] = set()
    for role in roles():
        found |= problems(role)
    return found


def listed() -> set[str]:
    lines = LISTED.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def test_every_role_runs_preflight_before_every_state() -> None:
    new = sorted(broken() - listed())
    assert not new, (
        "These roles break the preflight standard (see this test's docstring). Give the role its tasks/preflight; "
        f"never add it to tests/data/role_preflight_exceptions.txt: {new}"
    )


def test_no_validation_is_a_configure_step() -> None:
    """No exception for this one: the checks that guard every state live in tasks/preflight, not configure."""
    left = sorted(str(path.relative_to(ROOT)) for path in ROLES.glob("*/tasks/configure/00_validate*.yml"))
    assert not left, f"Move these to tasks/preflight (01_state.yml, 02_inputs.yml, ...): {left}"


def test_the_exception_list_only_shrinks() -> None:
    fixed = sorted(listed() - broken())
    assert not fixed, f"Fixed: remove these lines from tests/data/role_preflight_exceptions.txt: {fixed}"
