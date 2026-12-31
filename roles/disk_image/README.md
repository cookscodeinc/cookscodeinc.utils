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
| `disk_image_subdirectory` | `disk-images` | Folder under the destination the images and records go into, created by the role (root, `0700`), so backups never land at the top of the backup drive. Empty writes straight into the destination. |
| `disk_image_min_free_percent` | `10` | Free space (percent) the destination must still have after the copy. |
| `disk_image_device_prefixes` | `["/dev/disk/by-id/"]` | Stable paths a disk may be named under. |
| `disk_image_block_size` | `4M` | Block size for `dd`. |

## What a run does

1. Checks the settings, then finds the disk (`readlink -e`) and reads its type, size, serial and model (`lsblk`).
2. Refuses, changing nothing, unless: it is a whole disk with a known serial; nothing on it or its partitions is
   mounted; nothing is assembled from it (no running array, LVM or crypt); the destination exists, is not on this
   disk, and keeps `disk_image_min_free_percent` free with room for twice the disk (the temporary image and the
   archive, at worst, while both exist); no image or archive of the same name exists.
3. **Pauses with a DANGER notice** (disk, real device, model, serial, size, archive path, free space) and waits for
   you to **type the serial**. Any other answer stops the run; so does a run with no terminal (AWX, cron, a timer).
4. Copies the disk to a sparse image: `dd ... of=<folder>/<by-id name>-<UTC time>.img bs=4M iflag=fullblock
   conv=sparse,fsync` (empty blocks take no room), in `<destination>/<disk_image_subdirectory>/` (created, root
   `0700`). A large disk takes a long time; nothing is shown until it ends.
5. Proves the image identical to the disk (`cmp`).
6. Packs it: `tar --sparse --create --gzip --file <name>.img.tar.gz` (holes are skipped, data is gzipped).
7. Proves the archive identical to the disk too (unpacked to a stream and compared with `cmp`), then removes the
   temporary `.img`.
8. Writes `<name>.img.tar.gz.record.json`: device, serial, model, disk size, archive path, member name, archive
   size, `verified: cmp`, time.

If anything fails after the copy starts, this run's own partial files are removed and no record is written, so a
broken backup is never left behind or mistaken for a good one.

Restore (by hand, after checking the target disk twice):

```bash
tar --extract --to-stdout --gzip --file <name>.img.tar.gz <name>.img | sudo dd of=<disk> bs=4M conv=fsync
```

Check mode reads the disk and the destination but never pauses, copies or writes.
