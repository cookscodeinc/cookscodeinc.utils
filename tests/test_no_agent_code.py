# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""AI management lives in cookscodeinc.ai, never in this collection.

Someone with no AI setup must be able to use this collection unchanged. This file is the same in every collection
that has it. It reads the names and the text of everything in roles, playbooks and plugins, guides left out, and
there is no list of exceptions. Only files that Git tracks are read, so what a build leaves behind is not:

- no file, folder or line says "agent", apart from the programs of that name that have nothing to do with AI (OTHER);
- no account for an AI tool is made or named;
- nothing uses cookscodeinc.ai;
- playbooks/ holds one play for each role and nothing else.

The agent container (ALLOWED) is an app like every other container: its own role and play may name agents, and so may
the two plugins that sign in the programs inside it (ENROLLMENT).
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ALLOWED = "desktop_commander"
ENROLLMENT = ("claude_code_enrollment.py", "codex_device_enrollment.py")
# Programs and terms that say "agent" and are no AI agent.
OTHER = re.compile(
    r"(?i)\b(ssh|gpg|user|ctrl|control)[-_ ]?agents?(?![a-z])|\bheadplane[-_ ]agent\b|user_agent|cilium[-_](config[-_])?agent"
)
HITS = (
    ("says agent", re.compile(r"(?i)(?<![a-z])agents?(?![a-z])")),
    (
        "names an account for an AI tool",
        re.compile(r"(?i)\b(claude|codex)[-_ ](worker|user|account)\b"),
    ),
    ("uses cookscodeinc.ai", re.compile(r"\bcookscodeinc\.ai\b(?!/)")),
)


def tracked(root: Path) -> list[str]:
    """What Git tracks below roles, playbooks and plugins. Without such a list nothing is checked, so that fails."""
    git = ["git", "-c", "safe.directory=*", "ls-files", "-z", "--"]
    run = subprocess.run(
        [*git, "roles", "playbooks", "plugins"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    listed = [path for path in run.stdout.split("\0") if path]
    assert run.returncode == 0 and listed, f"Git lists no files in {root}: {run.stderr}"
    return sorted(listed)


def is_guide(rel: str) -> bool:
    return rel.endswith(".md") or "docs" in rel.split("/")


def found(root: Path) -> dict[str, str]:
    """Every name and every file that is about AI agents, with the reason."""
    hits: dict[str, str] = {}
    allowed = (
        f"roles/{ALLOWED}/",
        f"playbooks/{ALLOWED}.yml",
        *(f"plugins/action/{name}" for name in ENROLLMENT),
    )
    files = tracked(root)
    roles = {
        rel.split("/")[1]
        for rel in files
        if rel.startswith("roles/") and rel.count("/") > 1
    }
    for rel in files:
        top, path = rel.split("/")[0], root / rel
        if not path.is_file() or rel.startswith(allowed):
            continue
        if top == "playbooks" and not is_guide(rel):
            play = rel.split("/")
            if len(play) != 2 or path.suffix != ".yml" or path.stem not in roles:
                hits[rel] = "is no play of a role"
                continue
        if HITS[0][1].search(OTHER.sub("", rel)):
            hits[rel] = "is named for agents"
            continue
        if is_guide(rel):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            # The play that includes the agent container names it.
            said = OTHER.sub("", line)
            for why, pattern in HITS:
                if match := pattern.search(said):
                    hits[rel] = f"line {number} {why}: {match.group(0)}"
                    break
            if rel in hits:
                break
    return hits


def test_no_agent_code() -> None:
    hits = found(ROOT)
    assert not hits, (
        "Agent code belongs in cookscodeinc.ai, not in this collection. Move it there:\n"
        + "\n".join(f"  {path}: {why}" for path, why in sorted(hits.items()))
    )


def planted(tmp_path: Path, files: dict[str, str]) -> set[str]:
    for path, text in {"roles/app/tasks/main.yml": "[]\n", **files}.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")
    for command in (["init", "-q"], ["add", "--all", "--force"]):
        subprocess.run(["git", *command], cwd=tmp_path, check=True)
    return set(found(tmp_path))


def test_the_check_finds_what_is_planted(tmp_path: Path) -> None:
    files = {
        "roles/app/defaults/main.yml": "app_agent_home: /x\n",
        "roles/app/vars/main.yml": "a: /home/agent/workbench\n",
        "roles/app/files/agent_access.py": "print(1)\n",
        "roles/app/templates/a.j2": "user: codex-worker\n",
        "roles/app/tasks/ai.yml": "- include_role: {name: cookscodeinc.ai.example}\n",
        "playbooks/app_acceptance.yml": "[]\n",
    }
    assert planted(tmp_path, files) == set(files)


def test_the_check_passes_what_is_no_agent_code(tmp_path: Path) -> None:
    files = {
        "roles/app/tasks/more.yml": "a: ssh-agent gpg-agent User-Agent kea-ctrl-agent\n",
        "roles/app/templates/kea-ctrl-agent.conf.j2": "{}\n",
        "roles/app/README.md": "For agents: see cookscodeinc.ai.\n",
        "roles/app/meta/main.yml": "issues: https://example.org/cookscodeinc.ai/issues\n",
        f"roles/{ALLOWED}/defaults/main.yml": "desktop_commander_agent_tools: []\n",
        "playbooks/app.yml": "- hosts: all\n  roles: [app]\n",
        f"plugins/action/{ENROLLMENT[0]}": "# signs in the agent container's program\n",
        "playbooks/README.md": "words\n",
    }
    assert planted(tmp_path, files) == set()


def test_only_what_git_tracks_is_read(tmp_path: Path) -> None:
    root = tmp_path / "collection"
    assert planted(root, {}) == set()
    built = root / "plugins/example.egg-info/SOURCES.txt"
    built.parent.mkdir(parents=True)
    built.write_text("line about an agent\n", encoding="utf-8")
    assert found(root) == {}
    subprocess.run(["git", "add", "--force", "plugins"], cwd=root, check=True)
    assert set(found(root)) == {"plugins/example.egg-info/SOURCES.txt"}


def test_no_list_from_git_is_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    (tmp_path / "roles/app/tasks").mkdir(parents=True)
    (tmp_path / "roles/app/tasks/main.yml").write_text("[]\n", encoding="utf-8")
    with pytest.raises(AssertionError, match="Git lists no files"):
        found(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    with pytest.raises(AssertionError, match="Git lists no files"):
        found(tmp_path)
