# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export a verified, unused cloud image and its read-only package baseline.

Only the explicitly authorized, connected controller runs this helper.
No host mounts, image modifications, worker execution or package installation.
"""

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
from pathlib import Path


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def check_source(image: Path, expected: str) -> None:
    require(re.fullmatch(r"[0-9a-f]{64}", expected) is not None, "Invalid image digest")
    require(image.is_absolute() and image.resolve() == image, "Noncanonical image")
    require(
        image.is_relative_to(Path("/var/lib/libvirt/images")),
        "Outside verified image storage",
    )
    for parent in image.parents:
        info = parent.lstat()
        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0
            and not info.st_mode & 0o022,
            "Unsafe image ancestor",
        )
    info = image.lstat()
    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == 0
        and info.st_nlink == 1
        and not info.st_mode & 0o022
        and digest(image) == expected,
        "Image identity differs",
    )


def run(*args: str) -> bytes:
    result = subprocess.run(
        args,
        check=True,
        stdout=subprocess.PIPE,
        timeout=300,
        env={
            "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
            "LC_ALL": "C.UTF-8",
            "HOME": "/root",
            "LIBGUESTFS_BACKEND": "direct",
        },
    )
    require(len(result.stdout) <= 8 * 1024 * 1024, "Unexpected inspection output size")
    return result.stdout


def inspect_image(image: Path) -> bytes:
    info = json.loads(
        run("/usr/bin/qemu-img", "info", "-f", "qcow2", "--output=json", str(image))
    )
    require(
        info["format"] == "qcow2"
        and not info.get("encrypted", False)
        and not any(
            key in info
            for key in ("backing-filename", "full-backing-filename", "data-file")
        )
        and "data-file" not in info.get("format-specific", {}).get("data", {}),
        "Unsupported source storage",
    )
    command = (
        "/usr/bin/guestfish",
        "--ro",
        "--format=qcow2",
        "-a",
        str(image),
        "-i",
        "cat",
    )
    release = run(*command, "/etc/os-release").decode("utf-8")
    require(
        "ID=ubuntu" in release.splitlines()
        and 'VERSION_ID="22.04"' in release.splitlines(),
        "Only a verified Jammy image is supported for offline package export",
    )
    baseline = run(*command, "/var/lib/dpkg/status")
    require(
        baseline.endswith(b"\n") and b"\x00" not in baseline, "Invalid package baseline"
    )
    text = baseline.decode("utf-8")
    require(
        "Package: " in text and "Status: install ok installed" in text,
        "Empty or unrecognized package baseline",
    )
    return baseline


def private_directory(path: Path, uid: int) -> int:
    require(
        uid > 0 and path.is_absolute() and path.resolve() == path,
        "Unsafe controller workspace",
    )
    require(
        re.fullmatch(r"/[A-Za-z0-9_./-]+", str(path)) is not None,
        "Unsupported workspace path",
    )
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    info = os.fstat(fd)
    if info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
        os.close(fd)
        raise ValueError("Require an existing operator-owned mode 0700 workspace")
    return fd


def existing(fd: int, name: str, expected: str, uid: int) -> bool:
    try:
        source_fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
        )
    except FileNotFoundError:
        return False
    with os.fdopen(source_fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == uid
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600,
            "Unsafe existing export",
        )
        value = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
        require(value.hexdigest() == expected, "Existing export differs; no overwrite")
    return True


def publish(
    fd: int, name: str, data: Path | bytes, expected: str, owner: tuple[int, int]
) -> bool:
    uid, gid = owner
    if existing(fd, name, expected, uid):
        return False
    # Open relative to the reviewed directory descriptor; never follow or
    # replace a caller-controlled symlink. Only the two fixed names are used.
    temp = ".export-" + secrets.token_hex(16)
    output_fd = os.open(
        temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd
    )
    try:
        value = hashlib.sha256()
        with os.fdopen(output_fd, "wb") as output:
            if isinstance(data, bytes):
                output.write(data)
                value.update(data)
            else:
                with data.open("rb") as source:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        output.write(chunk)
                        value.update(chunk)
            require(value.hexdigest() == expected, "Export digest changed")
            output.flush()
            os.fchown(output.fileno(), uid, gid)
            os.fchmod(output.fileno(), 0o600)
            os.fsync(output.fileno())
        os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        os.unlink(temp, dir_fd=fd)
    os.fsync(fd)
    require(existing(fd, name, expected, uid), "Export publication failed")
    return True


def export(
    image: Path, expected: str, workspace: Path, uid: int, gid: int
) -> dict[str, object]:
    require(
        os.geteuid() == 0 and gid > 0,
        "Require authorized controller privilege escalation",
    )
    check_source(image, expected)
    fd = private_directory(workspace, uid)
    try:
        baseline = inspect_image(image)
        check_source(image, expected)
        baseline_sha = hashlib.sha256(baseline).hexdigest()
        image_name = "ubuntu-22.04-" + expected + ".img"
        baseline_name = "dpkg-status-" + expected
        # Check both existing exports before publishing either.
        existing(fd, image_name, expected, uid)
        existing(fd, baseline_name, baseline_sha, uid)
        image_changed = publish(fd, image_name, image, expected, (uid, gid))
        baseline_changed = publish(
            fd, baseline_name, baseline, baseline_sha, (uid, gid)
        )
        check_source(image, expected)
        return {
            "image": str(workspace / image_name),
            "image_sha256": expected,
            "baseline": str(workspace / baseline_name),
            "baseline_sha256": baseline_sha,
            "changed": image_changed or baseline_changed,
        }
    finally:
        os.close(fd)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("digest")
    parser.add_argument("workspace", type=Path)
    parser.add_argument("uid", type=int)
    parser.add_argument("gid", type=int)
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                export(args.image, args.digest, args.workspace, args.uid, args.gid)
            )
        )
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(1, "Baseline export stopped: " + str(exc) + "\n")


if __name__ == "__main__":
    main()
