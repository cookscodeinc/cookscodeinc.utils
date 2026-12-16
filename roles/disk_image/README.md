<!-- SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook -->
<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# cookscodeinc.utils.disk_image

> **DANGER tool.** It copies one whole disk into an image file and proves the copy identical. The disk is only read,
> but it is run on purpose, one disk at a time, from a dedicated play (ansible-config `playbooks/disks/backup.yml`,
> which `site.yml` never runs), after you type the disk's serial number.

Its record is what allows `cookscodeinc.utils.filesystem`'s wipe (`tasks_from: wipe`) to erase that disk: no verified
backup of the same serial and size, no wipe.

## Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `disk_image_device` | `""` | The whole disk, under `disk_image_device_prefixes` (never `/dev/sdX`, never a `-partN` link). Required. |
| `disk_image_destination` | `""` | Existing folder for the image and its record, not on the disk being copied. Required. |
| `disk_image_min_free_percent` | `10` | Free space (percent) the destination must still have after the copy. |
| `disk_image_device_prefixes` | `["/dev/disk/by-id/"]` | Stable paths a disk may be named under. |
| `disk_image_block_size` | `4M` | Block size for `dd`. |

## What a run does

1. Checks the settings, then finds the disk (`readlink -e`) and reads its type, size, serial and model (`lsblk`).
2. Refuses, changing nothing, unless: it is a whole disk with a known serial; nothing on it or its partitions is
   mounted; nothing is assembled from it (no running array, LVM or crypt); the destination exists, is not on this
   disk, and keeps `disk_image_min_free_percent` free after a full-size copy; no image of the same name exists.
3. **Pauses with a DANGER notice** (disk, real device, model, serial, size, image path, free space) and waits for you
   to **type the serial**. Any other answer stops the run; so does a run with no terminal (AWX, cron, a timer).
4. Copies: `dd if=<disk> of=<destination>/<by-id name>-<UTC time>.img bs=4M iflag=fullblock conv=sparse,fsync`
   (empty blocks stay sparse, so a mostly empty disk takes little room). A large disk takes a long time; nothing is
   shown until it finishes.
5. Proves the image identical to the disk (`cmp`). If it differs, the run stops and **no record is written**.
6. Writes `<image>.record.json`: device, serial, model, size, image path, `verified: cmp`, time.

Restore: `dd if=<image> of=<disk> bs=4M conv=fsync` (by hand, after checking the target disk twice).

Check mode reads the disk and the destination but never pauses, copies or writes.
