# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise the actual Autobuild role with isolated local Git fixtures."""

import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest
import yaml

from disk_standins import AS_ROOT, PATH, ROOT


@pytest.mark.parametrize("engine", ["make", "cmake", "meson-ninja"])
def test_build_local_source_and_legacy_clone(tmp_path: Path, engine: str) -> None:
    """Compile and install two refs without sudo, package management, or networking.

    The Make recipe reads FIXTURE_TEXT, so the build environment option is exercised too.
    """
    tools = {"make": ["make"], "cmake": ["cmake"], "meson-ninja": ["meson", "ninja"]}
    missing = [tool for tool in tools[engine] if shutil.which(tool) is None]
    if missing:
        pytest.skip(f"Build tools unavailable: {', '.join(missing)}")
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    (upstream / "fixture").write_text("fixture build\n", encoding="utf-8")
    recipes = {
        "make": (
            "Makefile",
            'all:\n\tprintf "$${FIXTURE_TEXT}\\n" > built.txt\n'
            'install:\n\tmkdir -p "$(PREFIX)/bin"\n'
            '\tcp built.txt "$(PREFIX)/bin/fixture"\n',
        ),
        "cmake": (
            "CMakeLists.txt",
            "cmake_minimum_required(VERSION 3.15)\n"
            "project(fixture LANGUAGES NONE)\n"
            "install(FILES fixture DESTINATION bin)\n",
        ),
        "meson-ninja": (
            "meson.build",
            "project('fixture')\ninstall_data('fixture', install_dir: get_option('bindir'))\n",
        ),
    }
    filename, recipe = recipes[engine]
    (upstream / filename).write_text(recipe, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(upstream)], check=True)
    subprocess.run(["git", "-C", str(upstream), "add", "."], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(upstream),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "Local build fixture",
        ],
        check=True,
    )
    versions = ["v1.0.0", "v1.1.0"]
    for version in versions:
        subprocess.run(["git", "-C", str(upstream), "tag", version], check=True)
    collections = tmp_path / "collections"
    namespace = collections / "ansible_collections" / "cookscodeinc"
    namespace.mkdir(parents=True)
    (namespace / "utils").symlink_to(ROOT, target_is_directory=True)
    role = "cookscodeinc.utils.autobuild"
    playbook = [
        {
            "name": "Test isolated source builds",
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": True,
            "become": False,
            "vars": {
                "ansible_python_interpreter": str(AS_ROOT),
                "autobuild_build_user": "{{ ansible_facts.user_id }}",
                "autobuild_manage_packages": False,
                "autobuild_install_become": False,
                "autobuild_source_root": str(tmp_path / "checkouts"),
                "autobuild_install_root": str(tmp_path / "installs"),
                "autobuild_package_root": str(tmp_path / "packages"),
            },
            "tasks": [
                {
                    "name": "Build both refs",
                    "ansible.builtin.include_role": {"name": role},
                    "vars": {
                        "autobuild_git_repo": {
                            "name": "fixture",
                            "url": str(upstream),
                            "tags": versions,
                        },
                        "autobuild_build": {
                            "enable": True,
                            "script": engine,
                            "install": True,
                            "jobs": 2,
                            "env": {"FIXTURE_TEXT": "fixture build"},
                        },
                    },
                },
                {
                    "name": "Exercise the legacy entry point",
                    "ansible.builtin.include_role": {
                        "name": role,
                        "tasks_from": "pkg-source-build-init-routine.yml",
                    },
                    "vars": {
                        "git_repo": {
                            "name": "clone-only",
                            "url": str(upstream),
                            "ref": versions[-1],
                        },
                        "build": {"enabled": False},
                    },
                },
                {
                    # Without explicit roots the locations derive from the build account's home at run
                    # time; argument validation must not need that lookup (it renders defaults first).
                    "name": "Derive the checkout root from build_paths",
                    "ansible.builtin.include_role": {"name": role},
                    "vars": {
                        "autobuild_source_root": "",
                        "autobuild_package_root": "",
                        "build_paths": {
                            "home": str(tmp_path / "derived"),
                            "pkg_store": str(tmp_path / "derived-packages"),
                        },
                        "autobuild_git_repo": {
                            "name": "derived",
                            "url": str(upstream),
                            "ref": versions[0],
                        },
                    },
                },
            ],
        }
    ]
    path = tmp_path / "playbook.yml"
    path.write_text(yaml.safe_dump(playbook), encoding="utf-8")
    config = tmp_path / "ansible.cfg"
    config.write_text("[defaults]\nretry_files_enabled = false\n", encoding="utf-8")
    env = {
        **os.environ,
        "PATH": PATH,
        "ANSIBLE_CONFIG": str(config),
        "ANSIBLE_COLLECTIONS_PATH": os.pathsep.join(
            [str(collections), sysconfig.get_paths()["purelib"]]
        ),
        "ANSIBLE_LOCAL_TEMP": str(tmp_path / "local-temp"),
        "ANSIBLE_REMOTE_TEMP": str(tmp_path / "remote-temp"),
        "ANSIBLE_FORKS": "1",
        "ANSIBLE_FORCE_COLOR": "0",
    }
    result = subprocess.run(
        [
            str(Path(sys.executable).parent / "ansible-playbook"),
            "-i",
            "localhost,",
            str(path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    for version in versions:
        target = (
            tmp_path
            / "installs"
            / "fixture"
            / f"fixture-{version[1:]}"
            / "bin"
            / "fixture"
        )
        assert target.read_text(encoding="utf-8") == "fixture build\n"
    assert (tmp_path / "checkouts" / "clone-only" / filename).is_file()
    assert (tmp_path / "derived" / "derived" / filename).is_file()
    assert len(list((tmp_path / "checkouts").glob("fixture-*"))) == 2

    # Removal: first the installs only, then (teardown) the checkouts too. The clone-only checkout of the same
    # upstream and the build of another repository name are left alone.
    def remove(sources: bool) -> None:
        plays = [
            {
                **playbook[0],
                "name": "Remove the fixture build",
                "tasks": [
                    {
                        "name": "Remove every installed version",
                        "ansible.builtin.include_role": {
                            "name": role,
                            "tasks_from": "uninstall.yml",
                        },
                        "vars": {
                            "autobuild_git_repo": {
                                "name": "fixture",
                                "url": str(upstream),
                            },
                            "autobuild_build": {"enable": True, "script": engine},
                            "autobuild_remove_sources": sources,
                        },
                    }
                ],
            }
        ]
        removal = tmp_path / f"remove-{sources}.yml"
        removal.write_text(yaml.safe_dump(plays), encoding="utf-8")
        run = subprocess.run(
            [
                str(Path(sys.executable).parent / "ansible-playbook"),
                "-i",
                "localhost,",
                str(removal),
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert run.returncode == 0, run.stdout + run.stderr

    remove(sources=False)
    assert not (tmp_path / "installs" / "fixture").exists()
    assert len(list((tmp_path / "checkouts").glob("fixture-*"))) == 2
    remove(sources=True)
    assert not list((tmp_path / "checkouts").glob("fixture-*"))
    assert (tmp_path / "checkouts" / "clone-only" / filename).is_file()
    assert (tmp_path / "derived" / "derived" / filename).is_file()
    remove(sources=True)  # nothing left to remove: still succeeds
