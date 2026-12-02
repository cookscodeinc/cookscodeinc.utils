# SPDX-FileCopyrightText: Copyright (c) 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Release planning and source packaging regressions on disposable repositories."""

import runpy
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = runpy.run_path(str(ROOT / ".github/scripts/release_plan.py"))


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def commit(root: Path, message: str) -> str:
    # Synthetic fixture history only. No project commits or remote operations.
    git(root, "add", "-A")
    git(root, "commit", "--allow-empty", "-m", message)
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "fixture"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Synthetic Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "Makefile").write_text("VERSION := 1.2.3\n")
    (root / "pyproject.toml").write_text('[project]\nversion = "1.2.3"\n')
    (root / "cookiecutter.json").write_text('{"version":"0.1.0"}\n')
    return root, commit(root, "chore: synthetic baseline")


def test_internal_symlink_allowed_external_symlink_rejected(
    repository: tuple[Path, str], tmp_path: Path
) -> None:
    root, _ = repository
    (root / "nested").mkdir()
    (root / "nested" / "Makefile").symlink_to("../Makefile")
    head = commit(root, "test: internal symlink")
    TOOLS["package_source"](root, head, "1.2.3", tmp_path / "safe")
    (root / "nested" / "external").symlink_to("../../outside")
    head = commit(root, "test: external symlink")
    with pytest.raises(ValueError, match="Unsafe release symlink"):
        TOOLS["package_source"](root, head, "1.2.3", tmp_path / "unsafe")


def test_internal_directory_symlink(
    repository: tuple[Path, str], tmp_path: Path
) -> None:
    root, _ = repository
    (root / "shared" / "nested").mkdir(parents=True)
    (root / "shared" / "nested" / "file.txt").write_text("fixture")
    (root / "template").mkdir()
    (root / "template" / "includes").symlink_to("../shared", target_is_directory=True)
    head = commit(root, "test: shared template directory")
    output = tmp_path / "safe-directory"
    TOOLS["package_source"](root, head, "1.2.3", output)
    with zipfile.ZipFile(output / "source-v1.2.3.zip") as archive:
        assert archive.read("template/includes") == b"../shared"
        assert archive.read("shared/nested/file.txt") == b"fixture"
    (root / "shared" / "nested" / "link").symlink_to("file.txt")
    head = commit(root, "test: nested link within shared directory")
    with pytest.raises(ValueError, match="Unsafe release symlink"):
        TOOLS["package_source"](root, head, "1.2.3", tmp_path / "unsafe-directory")


def test_source_zip_rejects_unsafe_link(tmp_path: Path) -> None:
    head = "a" * 40
    path = tmp_path / "source-v1.2.3.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.comment = head.encode("ascii")
        info = zipfile.ZipInfo("template/link")
        info.create_system = 3
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "../../outside")
    with pytest.raises(ValueError, match="Unsafe release symlink"):
        TOOLS["verify_candidate_archive"](path, head, "1.2.3", {"kind": "source"})
