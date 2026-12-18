# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read, and when asked repair, the answer files Windows saved on a guest's disk (C:\\Windows\\Panther).

Run by state/windows_oobe_repair.yml as: python3 -c <this file> check|repair DISK FORMAT
"repair" reads the component to add to the oobeSystem pass on stdin.

Uses the libguestfs Python bindings with the direct backend. It inspects the disk for its one Windows install, mounts
C: (read-only to check; with remove_hiberfile to repair, because a guest shut down by Windows may leave C: hibernated
and ntfs-3g then refuses to write; out-of-box setup holds no user data), finds the saved answer files whatever their
case, and adds the component where the oobeSystem pass lacks it.

Prints one JSON object: {"root": ..., "files": [{"path": ..., "needs_repair": ...}], "repaired": [...]}. Any
libguestfs error ends with exit code 1 and the error on stderr, so the play stops and shows it.
"""

from __future__ import annotations

import importlib
import json
import re
import sys
from typing import NoReturn

CANDIDATES = (("Windows", "Panther", "unattend.xml"), ("Windows", "Panther", "Unattend", "unattend.xml"))
OOBE_START = re.compile(r'<settings\b[^>]*\bpass\s*=\s*"oobeSystem"[^>]*>')
LOCALE = 'name="Microsoft-Windows-International-Core"'
BOMS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))


def stop(message: str) -> NoReturn:
    sys.stderr.write(message + "\n")
    sys.exit(1)


def decode(raw: bytes) -> tuple[str, bytes, str]:
    for bom, encoding in BOMS:
        if raw.startswith(bom):
            return raw[len(bom):].decode(encoding), bom, encoding
    return raw.decode("utf-8"), b"", "utf-8"


def needs_repair(text: str) -> bool:
    start = OOBE_START.search(text)
    if start is None:
        return False
    end = text.find("</settings>", start.end())
    return LOCALE not in text[start.end():end if end >= 0 else len(text)]


def repaired(text: str, component: str) -> str:
    start = OOBE_START.search(text)
    return text[:start.end()] + component + text[start.end():]


def find(g, parts: tuple[str, ...]) -> str | None:
    here = "/"
    for part in parts:
        if not g.is_dir(here):
            return None
        names = {name.lower(): name for name in g.ls(here)}
        if part.lower() not in names:
            return None
        here = here.rstrip("/") + "/" + names[part.lower()]
    return here if g.is_file(here) else None


def bindings():
    try:
        return importlib.import_module("guestfs")
    except ImportError:
        stop("The libguestfs Python bindings are missing (python3-guestfs, or python3-libguestfs on RHEL); "
             "set libvirt_guest_windows_repair_install_tools: true. Nothing was changed.")


def mount_windows(g, disk: str, mode: str) -> str:
    """Mount the one Windows install's C: at / and return its device."""
    roots = g.inspect_os()
    if len(roots) != 1:
        stop(f"Expected one operating system on {disk}, found {len(roots)} ({', '.join(roots) or 'none'}). "
             "Nothing was changed.")
    root = roots[0]
    if g.inspect_get_type(root) != "windows":
        stop(f"The operating system on {disk} is {g.inspect_get_type(root)}, not Windows. Nothing was changed.")
    device = g.inspect_get_mountpoints(root).get("/", root)
    if mode == "check":
        g.mount_ro(device, "/")
    else:
        try:
            g.mount_options("remove_hiberfile", device, "/")
        except RuntimeError:
            g.mount(device, "/")
    return device


def scan(g, mode: str, component: str, result: dict) -> None:
    """Record each saved answer file and, in repair mode, add the component where the oobeSystem pass lacks it."""
    for parts in CANDIDATES:
        path = find(g, parts)
        if path is None:
            continue
        text, bom, encoding = decode(g.read_file(path))
        broken = needs_repair(text)
        result["files"].append({"path": path, "needs_repair": broken})
        if mode == "repair" and broken:
            g.write(path, bom + repaired(text, component).encode(encoding))
            result["repaired"].append(path)


def main() -> None:
    if len(sys.argv) != 4 or sys.argv[1] not in ("check", "repair"):
        stop("usage: windows_oobe_answer_file.py check|repair DISK FORMAT")
    mode, disk, disk_format = sys.argv[1:]
    component = sys.stdin.read().strip() if mode == "repair" else ""
    if mode == "repair" and LOCALE not in component:
        stop("repair needs the Microsoft-Windows-International-Core component on stdin; nothing was changed.")
    g = bindings().GuestFS(python_return_dict=True)
    result: dict = {"files": [], "repaired": []}
    try:
        g.set_backend("direct")
        g.add_drive_opts(disk, format=disk_format, readonly=(mode == "check"))
        g.launch()
        result["root"] = mount_windows(g, disk, mode)
        scan(g, mode, component, result)
        g.sync()
        g.umount_all()
        g.shutdown()
    except RuntimeError as error:
        stop(f"libguestfs could not {'read' if mode == 'check' else 'repair'} {disk}: {error}")
    finally:
        g.close()
    print(json.dumps(result))


if __name__ == "__main__":
    main()
