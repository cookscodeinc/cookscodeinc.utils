# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Take the first boot's medium off a running guest (entry point first_boot_media).

virt-install starts a new guest with the generated cloud-init ISO in a CD drive and saves the guest's definition
with that drive empty. The running guest keeps the medium until it is shut off once, and this role's start check
(connected_lifecycle_probe.py) refuses a running guest whose CD drive holds a medium.

This program finds every CD drive that holds a medium in the running guest and none in its saved definition, and
with "eject" empties exactly those drives in the running guest. A medium the saved definition also has is the
guest's own and is never touched. A guest that is not running has nothing to take off: it starts from its saved
definition.

Usage: first_boot_media.py URI NAME UUID inspect|eject
Prints one line of JSON: {"state": ..., "media": [drive, ...], "changed": true|false}
"""

import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

NAME = r"[a-z][a-z0-9-]{0,62}"
UUID = r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"
DRIVE = r"(sd|hd|vd)[a-z]{1,2}"
# Longer than libvirt's own wait for a busy guest (30 seconds), so libvirt's reason is the one that is shown.
TIMEOUT = 60


def refuse(message):
    sys.exit("First boot medium refused: " + message)


def virsh(uri, *arguments):
    result = subprocess.run(
        ["virsh", "-c", uri, *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=TIMEOUT,
        env={**os.environ, "LC_ALL": "C"},
    )
    if result.returncode != 0:
        refuse(f"virsh {arguments[0]} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def holds_medium(drive):
    """A drive holds a medium when its source names one.

    After a medium is taken out of a running guest, libvirt's running definition keeps an empty
    <source index='N'/> on the drive (its place in the storage chain enumeration); that names nothing.
    """
    source = drive.find("source")
    return source is not None and (bool(set(source.attrib) - {"index"}) or len(source) > 0)


def cd_drives(definition):
    """The CD drives of one definition: drive name -> whether it holds a medium."""
    drives = {}
    for disk in ET.fromstring(definition).findall("./devices/disk"):
        if disk.get("device") != "cdrom":
            continue
        target = disk.find("target")
        name = "" if target is None else target.get("dev", "")
        if re.fullmatch(DRIVE, name) is None:
            refuse(f"unexpected CD drive name {name!r}")
        drives[name] = holds_medium(disk)
    return drives


def left_from_first_boot(uri, uuid):
    live = cd_drives(virsh(uri, "dumpxml", uuid))
    saved = cd_drives(virsh(uri, "dumpxml", "--inactive", uuid))
    return sorted(name for name, holds in live.items() if holds and not saved.get(name, False))


def main(arguments):
    if len(arguments) != 4 or arguments[3] not in ("inspect", "eject"):
        refuse("usage: first_boot_media.py URI NAME UUID inspect|eject")
    uri, name, uuid, action = arguments
    if re.fullmatch(NAME, name) is None or re.fullmatch(UUID, uuid) is None:
        refuse("the guest is given by its name and its UUID")
    # virsh answers "domuuid" for a name only; everything after this goes by the UUID.
    if virsh(uri, "domuuid", name).strip() != uuid:
        refuse(f"{name} is not the guest {uuid}")
    state = virsh(uri, "domstate", uuid).strip()
    if state != "running":
        print(json.dumps({"state": state, "media": [], "changed": False}))
        return 0
    media = left_from_first_boot(uri, uuid)
    if action == "eject":
        for drive in media:
            virsh(uri, "change-media", uuid, drive, "--eject", "--live")
        still = left_from_first_boot(uri, uuid)
        if still:
            refuse("still in the running guest after the eject: " + ", ".join(still))
    print(json.dumps({"state": state, "media": media, "changed": action == "eject" and bool(media)}))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, subprocess.SubprocessError, ET.ParseError) as error:
        refuse(f"{type(error).__name__}: {error}")
