<!-- SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# cookscodeinc.utils.filesystem

Makes filesystems (ext4 or xfs) on listed devices. It does nothing else, so the one dangerous step stays small and
easy to check:

- a filesystem of the wanted type already on the device is **adopted** and reported, never reformatted or relabelled;
- a **blank** device is formatted only in a play that sets `filesystem_format_allowed: true`, with
  `format_approved: true` on the target **and** a typed confirmation at a DANGER pause;
- **anything else** on the device (another filesystem, a RAID member, LUKS, swap, a partition table or any signature
  `wipefs` sees) stops the run. The role never erases anything: clearing a reused disk is a manual
  `wipefs --all` after a backup.

Arrays are made by `cookscodeinc.pkgs.mdadm`; mounting is done by `cookscodeinc.utils.storage_layout` (by the UUID this
role reports).

## Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `filesystem_state` | `present` | `present` keeps the listed filesystems. `absent` and `teardown` change nothing on any device and leave the tools installed. |
| `filesystem_debug` | `false` | Show the state and the listed devices. |
| `filesystem_targets` | `[]` | Items: `device`, `type` (`ext4` or `xfs`), `label` (up to 12 letters, digits, `_` or `-`), optional `expected_size_bytes`, optional `format_approved` (`false`). |
| `filesystem_format_allowed` | `false` | Whether this play may format. `false` only adopts and warns, so a general run (such as `site.yml`) can never erase a disk; a dedicated disk setup play sets `true`. |
| `filesystem_device_prefixes` | `["/dev/disk/by-id/", "/dev/md/"]` | Stable paths a device must use. `/dev/sdX` is refused: it can change between boots. |

After a run, `filesystem_results` holds `{device: {type, label, uuid}}` for each target.

## Example

```yaml
filesystem_state: present
filesystem_targets:
  - device: "/dev/md/vmstore"
    type: "ext4"
    label: "vmstore"
    format_approved: true
```

## How a target is handled

1. Settings are checked first: a device under a stable prefix (no `..`), a known type, a valid label, a positive size
   when given, each device and label listed once.
2. The device must exist (`readlink -e`).
3. `blkid --probe` and `wipefs --no-act` read what is on it.
4. **The wanted type is there:** adopted. A different label gives a warning and is kept.
5. **Something else is there:** the run stops, naming what was found. Nothing is changed.
6. **Blank, in a play with `filesystem_format_allowed: false`** (the default): a warning, nothing else.
7. **Blank, in a play that allows formatting:** formatting needs `format_approved`, and then the device must be a
   disk, partition, md array, LVM volume or crypt mapping (`lsblk TYPE`), not mounted, with nothing under it, and
   exactly `expected_size_bytes` when set. Then the run **pauses with a DANGER notice** showing the device, what it
   resolves to, its type and size, and the new filesystem, and waits for you to **type the label** and press Enter.
   Any other answer stops the run; so does a run with no terminal (AWX, cron, a timer), because Ansible gets no answer
   there. Only then does `mkfs.<type> -q -L <label> <device>` run. Check mode never formats and never pauses.
8. The type, label and UUID are reported; put the UUID in `storage_layout_filesystems`.

The tools (`e2fsprogs`, `xfsprogs`) are installed for the types listed and never removed: `fsck` for mounted
filesystems needs them.

## DANGER tool: wiping a disk (`tasks_from: wipe`)

Clears every signature on one whole disk and its partitions (`wipefs --all`, partitions first, then the disk), so the
disk is blank for `cookscodeinc.pkgs.mdadm` or this role. Run it only from ansible-config `playbooks/disks/wipe.yml`
(never from `site.yml`), naming the disk on the command line:

| Variable | Meaning |
| --- | --- |
| `filesystem_wipe_device` | The whole disk under `filesystem_wipe_device_prefix` (`/dev/disk/by-id/`; never `/dev/sdX`, never a `-partN` link). Command line only. |
| `filesystem_wipe_records` | The folder holding its `cookscodeinc.utils.disk_image` record. Command line only. |

It refuses, changing nothing, unless the disk is a whole disk with a known serial, nothing on it is mounted (so never
the root disk), nothing is assembled from it (no running array, LVM or crypt), and a **verified backup record for the
same serial and size** exists with its `.img.tar.gz` archive still there at the size the record names. Then it **pauses with a DANGER notice**
(disk, model, serial, size, what it holds, the backup) and waits for you to **type the serial**; any other answer, or
no terminal, stops the run.

## Retiring a disk

Unmount it with `cookscodeinc.utils.storage_layout` (state absent for that entry), take it out of
`filesystem_targets`, back it up, then clear it by hand with `wipefs --all <device>`.
