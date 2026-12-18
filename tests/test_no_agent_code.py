# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""AI management lives in cookscodeinc.ai, never in this collection (decided).

Someone with no AI setup must be able to use this collection unchanged. So no role variable, entry point, file or
playbook here is about agents, and no task, setting, template, file or playbook uses cookscodeinc.ai (a README or
guide may point to it). What was already here when this check was added is listed, with the reason, in
tests/data/agent_code_exceptions.txt; that list only shrinks. New agent code goes in cookscodeinc.ai, for example a
<service>_agent_access role.
"""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
EXCEPTIONS = ROOT / "tests" / "data" / "agent_code_exceptions.txt"
WORD = "agent"


def keys(path: Path) -> list[str]:
    if not path.is_file():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [str(key) for key in data] if isinstance(data, dict) else []


def is_guide(path: Path) -> bool:
    return path.suffix == ".md" or "docs" in path.relative_to(ROOT).parts


def found() -> set[str]:
    """Every agent name and every use of cookscodeinc.ai in roles, playbooks and plugins."""
    hits: set[str] = set()
    for role in sorted(p for p in (ROOT / "roles").glob("*") if p.is_dir()):
        names = keys(role / "defaults/main.yml") + keys(role / "vars/main.yml")
        spec = role / "meta/argument_specs.yml"
        if spec.is_file():
            specs = (yaml.safe_load(spec.read_text(encoding="utf-8")) or {}).get(
                "argument_specs"
            ) or {}
            for entry, body in specs.items():
                if WORD in str(entry).lower():
                    hits.add(f"entry point: {role.name}.{entry}")
                names += [str(name) for name in ((body or {}).get("options") or {})]
        hits |= {
            f"variable: {role.name}.{name}" for name in names if WORD in name.lower()
        }
    for top in ("roles", "playbooks", "plugins"):
        for path in sorted((ROOT / top).rglob("*")):
            rel = path.relative_to(ROOT).as_posix()
            if WORD in path.name.lower():
                hits.add(f"path: {rel}")
            if path.is_file() and not is_guide(path):
                try:
                    text = path.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                if "cookscodeinc.ai" in text:
                    hits.add(f"uses cookscodeinc.ai: {rel}")
    return hits


def listed() -> set[str]:
    """The exceptions: one per line, `finding  # reason`; blank lines and lines starting with # are notes."""
    lines = (
        EXCEPTIONS.read_text(encoding="utf-8").splitlines()
        if EXCEPTIONS.is_file()
        else []
    )
    entries = {
        line.split("  #", 1)[0].strip()
        for line in lines
        if line.strip() and not line.startswith("#")
    }
    return entries


def test_no_new_agent_code() -> None:
    new = sorted(found() - listed())
    assert not new, (
        "Agent code belongs in cookscodeinc.ai, not in this collection (~/PRODUCT_LINE.md, owner 2026-12-12). "
        f"Move it there: {new}"
    )


def test_the_exception_list_only_names_what_is_still_here() -> None:
    gone = sorted(listed() - found())
    assert (
        not gone
    ), f"Remove these lines from tests/data/agent_code_exceptions.txt, they are fixed: {gone}"


def test_every_exception_gives_its_reason() -> None:
    lines = (
        EXCEPTIONS.read_text(encoding="utf-8").splitlines()
        if EXCEPTIONS.is_file()
        else []
    )
    bare = [
        line
        for line in lines
        if line.strip() and not line.startswith("#") and "  # " not in line
    ]
    assert not bare, f"Give each exception its reason after '  # ': {bare}"
