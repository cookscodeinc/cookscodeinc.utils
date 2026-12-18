# cookscodeinc.utils.storage_layout

Where data lives on a host, declared in Ansible. Roles keep their standard paths (`/opt/<app>`, `/var/lib/...`);
this role decides which disk backs such a path, with a bind mount in `/etc/fstab`, and watches the free space of the
paths you list. It never moves, hides or deletes data on its own.

The defaults hold no paths and no disks: a host's layout is site information and belongs in that host's host_vars.

## Variables

| Variable | Default | Meaning |
| --- | --- | --- |
| `storage_layout_state` | `present` | `present` mounts the listed bind mounts and keeps their fstab lines; `absent` and `teardown` unmount them and remove their fstab lines. Data on the backing disk is never deleted. |
| `storage_layout_filesystems` | `[]` | Backing filesystems mounted by UUID before the bind mounts: `path` (empty mount point), `uuid` (from `blkid`), `fstype` (`ext4`, `xfs` or `btrfs`), optional `opts` (default `defaults`). Never formatted by this role. |
| `storage_layout_mounts` | `[]` | Bind mounts: `path` (the standard path), `source` (the folder on the backing disk, under `backing`), `backing` (the backing disk's mount point), optional `move` or `over_existing` (default `false`, not both). |
| `storage_layout_watch_paths` | `[]` | Paths whose filesystems are checked for free space on every present run. |
| `storage_layout_min_free_percent` | `15` | Free space (percent) below which a watched path is reported. |
| `storage_layout_fail_on_low_space` | `false` | Stop the run instead of only reporting. |
| `storage_layout_debug` | `false` | Show the state, the mounts and the watched paths. |

Example (in a host's host_vars):

```yaml
storage_layout_filesystems:
  - path: "/mnt/fast"
    uuid: "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
    fstype: "ext4"
storage_layout_mounts:
  - path: "/srv/data"
    source: "/mnt/fast/srv-data"
    backing: "/mnt/fast"
    move: true
storage_layout_watch_paths: ["/", "/mnt/fast"]
```

## What a present run does

Each backing filesystem first: the run stops, changing nothing, unless `blkid` finds the UUID with the listed type
and the mount point is either empty or already that filesystem. Then it is mounted by UUID with its fstab line kept.
This role never formats a disk.

Then, per bind mount:

1. The backing disk must be a mounted filesystem (`findmnt`); otherwise the run stops and nothing is created on the
   disk below it.
2. The source folder is created on the backing disk if missing.
3. If the path is already a bind mount of that source, only its fstab line is kept (an existing hand-made line is
   adopted without a remount). If the path is mounted from anything else, the run stops.
4. If the path is missing or empty, it is mounted (`bind,x-systemd.requires=<backing>`, so the boot waits for the
   backing disk).
5. If the path holds data and is not mounted, the run stops with the move procedure below, unless the entry chooses:
   - `move: true`: the role does steps 2 to 5 of that procedure itself (see "Moving with move: true"), or
   - `over_existing: true`: mount over it on purpose (that data then stays hidden underneath as an extra copy).

Then the watched paths are checked: any filesystem below `storage_layout_min_free_percent` free is reported (or stops
the run with `storage_layout_fail_on_low_space`).

## Moving existing data (once per path)

The role prints these steps with the real paths. Each step can be undone until the last one.

1. See what uses the path (`sudo lsof +D <path>`) and stop those services.
2. Copy: `sudo rsync -aHAX --info=progress2 <path>/ <source>/`
3. Verify: `sudo rsync -aHAXn --delete --itemize-changes <path>/ <source>/` prints nothing when the copy is identical.
4. Set the old folder aside on the same disk (instant): `sudo mv <path> <path>.premove`, then `sudo mkdir <path>`.
5. Run the role again: it mounts the source at the path.
6. Start the services and check them.
7. Only then: `sudo rm -rf -- <path>.premove`.

## Moving with move: true

Every check comes before any change; a failed check stops the run and leaves the original where it was:

- nothing uses the path (`lsof +D`): stop the services (for VMs: shut them down) first;
- the source folder is empty and `<path>.premove` does not exist;
- the backing disk keeps `storage_layout_min_free_percent` free after the copy (`du` of the path against `df` of the
  backing disk).

Then the role copies (`rsync -aHAX --sparse --numeric-ids`, so sparse VM disks stay sparse), proves the copy
identical by checksums (`rsync --checksum --dry-run` must list nothing), renames the original to `<path>.premove`
(same disk, instant), recreates the empty path with its owner and mode, and mounts. Start the services and check
them; then remove `<path>.premove` by hand (step 7 above). The role never deletes it.

## absent and teardown

A mount in use (`fuser --mount`) stops the run. Otherwise the fstab line is removed and the path unmounted; the path
folder itself stays (empty), and the data stays in the source folder on the backing disk. Copy it back first if the
services should keep it. The backing filesystems are then unmounted the same way (busy check first) and their fstab
lines removed; their data stays on the disk.
