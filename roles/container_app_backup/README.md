# Container app backup

A full backup every night of one app that runs in Docker Compose, and the proof that it can be restored.

**What happens every night, in this order:**

1. Everything the app has is copied to the backup disk while the app runs. This is the long part, and nobody notices it.
2. The app is stopped.
3. Only what changed since step 1 is copied again, and always the database. Now the copy is exact.
4. The app is started again. **It is down for steps 2 to 4 only, normally some seconds.** The copy in step 3 has a time
   limit (30 minutes unless you change it): after it the copy is given up and the app is started. Only a Docker that
   does not work itself can keep the app down longer; then the start is tried every minute until it succeeds.
5. The copied database is checked. Only then does the copy count as a backup and get its name, the date and time.
6. Backups that are too old are removed. The three newest always stay, and a night that failed removes nothing.

If anything goes wrong on the way, the app is started again and the older backups stay as they are. If something could
not be copied because it lies behind a link to another place, the run says so.

The role holds nothing about one app: the role that deploys an app calls it with the app's values, as it calls
`cookscodeinc.utils.container_engine`. Users: `cookscodeinc.docker.forgejo` and `cookscodeinc.docker.vikunja`.

The host needs systemd 244 or newer, Python 3.9 or newer, Docker with Compose v2, and a backup disk with hard links and
exact file times (ext4, xfs, btrfs). The app's database is SQLite. The role installs rsync.

## Use

```yaml
- name: Back up Example every day
  ansible.builtin.include_role:
    name: cookscodeinc.utils.container_app_backup
  vars:
    container_app_backup_state: "present"
    container_app_backup_app: "Example"
    container_app_backup_unit: "example-backup"
    container_app_backup_dir: "/mnt/backup-disk/example"
    container_app_backup_mount_point: "/mnt/backup-disk"
    container_app_backup_project: "/opt/example"
    container_app_backup_service: "web"
    container_app_backup_answers_url: "http://127.0.0.1:8080/health"
    container_app_backup_sources:
      - {name: "data", volume: "example_data"}
      - {name: "deployment", path: "/opt/example"}
    container_app_backup_database: {source: "data", paths: ["example.db"], table: "users"}
```

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `container_app_backup_state` | str | `present` installs the daily backup. `absent` and `teardown` remove the timer, the program, its settings and its state; an app that a backup left stopped is started first. No state deletes a backup. | `"present"` |
| `container_app_backup_app` | str | The app's name in messages and records. Required. | `""` |
| `container_app_backup_unit` | str | Name of the units and of the folders in `/opt`, `/etc` and `/var/lib`; it ends in `-backup`. Required. | `""` |
| `container_app_backup_dir` | path | Folder that holds this app's backups. A folder of its own: the role closes it to every account but root, so it refuses one that holds other things or another app's backups. | `""` |
| `container_app_backup_mount_point` | str | Mount point of the backup disk. A run refuses while nothing is mounted there, so a missing disk never fills the system disk. Empty: no check. | `""` |
| `container_app_backup_time` | str | Time of day of the run, `HH:MM`, by the host's own clock and time zone (`timedatectl` shows it). | `"04:30"` |
| `container_app_backup_keep_days` | int | Days a backup is kept. The three newest always stay. | `14` |
| `container_app_backup_min_free_gib` | int | GiB that must stay free on the backup disk after a run. | `20` |
| `container_app_backup_project` | path | Folder of the app's Compose file. | `""` |
| `container_app_backup_service` | str | The app's service in that file (one container). | `""` |
| `container_app_backup_answers_url` | str | Address that answers with a good status when the app runs. | `""` |
| `container_app_backup_stop_seconds` | int | Seconds the app gets to stop by itself. | `120` |
| `container_app_backup_longest_stop_minutes` | int | Longest time a backup may keep the app stopped. After it the copy is ended, the app is started and the run fails. | `30` |
| `container_app_backup_sources` | list | The folders the app writes: `name` (folder in the backup) and `path` or `volume` (a Docker volume). Copied while the app is stopped. | `[]` |
| `container_app_backup_host_paths` | list | Settings and state of the app's helpers on the host, paths or patterns. Kept under `host/`, copied while the app runs. | `[]` |
| `container_app_backup_accepted_links` | list | Links that lead out of everything that is copied and that you accept as a gap (paths on the host or patterns). Any other makes the proof fail. | `[]` |
| `container_app_backup_database` | dict | `source` (name of a source), `paths` (where the database may be inside it) and `table` (one it must have). | `{}` |

## What a backup is

`<folder>/<time in UTC>`, for example `20260131T043000Z`, with one folder for each source, `host/`, and `backup.json`
(when it was made, the app's image, sizes, how long the app was stopped, where each folder came from). Each one is
complete by itself; a file that did not change is stored once and shown in every backup (a hard link), so a day costs
only what changed. It also means that a damaged spot on the disk damages that file in every backup: a second copy in
another place is a separate step.

**Not in a backup:** what lies behind a link that leads out of everything listed (the link is kept, not its content),
anything outside the listed folders, and the backup program's own settings and state. A run never hides such a gap: it
prints a line for each of these links, writes them into `backup.json` (`links_outside`), and the proof fails until you
back up the target as a source of its own or accept the link in `container_app_backup_accepted_links`. The nightly run
itself does not fail for it. A link that an app made inside its container can be listed although nothing is missing,
because its target is a path of the container; accept those. A link on the way to the database stops the run.

## What stops a run, and what starts the app again

A run stops before it touches the app when nothing is mounted on the mount point, or when the copy would leave too
little room. The room is counted from the files rsync would write, also those with nothing but a new owner or mode.
Until a backup is complete its folder is called `.unfinished-...`.

The app is started again whatever happens: when a copy fails or takes too long, when the run is stopped or killed
(`ExecStopPost`), and at the next boot when the host went down in between. When the start itself fails, for example
because Docker is down, `<unit>-start-again.service` tries again every minute until the app runs. A container that was
stopped before the backup is copied as it is and stays stopped. The program only stops and starts the container that
exists: it never creates one and never pulls an image.

## The proof

An app's role proves a backup in its own `backup_accept` entry point, with these three (`tasks_from`):

- `restore_stand_in` makes a backup now, restores it into `<folder>/.stand-in`, compares every file by checksum, and
  sets the fact `container_app_backup_restored`: `name`, `path`, and the `image` and `image_id` of the app's container.
  It needs as much room as the data itself, for that time.
- The app's role lets that image open the stand-in without network, and checks what it knows about its app.
- `remove_stand_in`, in an `always` block. A nightly run also removes one that is older than a day.
- `check_last_run`, last: it fails when the new backup has a gap nobody accepted (a link that leads out of it), and when
  the run before this one had failed or was more than 36 hours ago.

```yaml
- name: Prove the backup
  vars:
    container_app_backup_app: "Example"
    container_app_backup_unit: "example-backup"
    container_app_backup_dir: "/mnt/backup-disk/example"
  block:
    - name: Restore it and open it with the running version
      block:
        - ansible.builtin.include_role: {name: cookscodeinc.utils.container_app_backup, tasks_from: restore_stand_in}
        - name: The app's own proof goes here
          ansible.builtin.debug: {var: container_app_backup_restored}
      always:
        - ansible.builtin.include_role: {name: cookscodeinc.utils.container_app_backup, tasks_from: remove_stand_in}
    - ansible.builtin.include_role: {name: cookscodeinc.utils.container_app_backup, tasks_from: check_last_run}
```

## How to see that it worked

```bash
systemctl list-timers example-backup.timer                                                       # the next and the last run
sudo python3 -I /opt/example-backup/backup.py status /etc/example-backup/config.json             # how the last run went
journalctl -u example-backup                                                                     # what it said
```

A run also shows the time of the next backup each time it installs or checks the timer.

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.
