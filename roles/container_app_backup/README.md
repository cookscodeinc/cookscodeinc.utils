# Container app backup

A full backup every day of one app that runs in Docker Compose, made by a systemd timer, and the proof that it can be
restored. It holds nothing about one app: the role that deploys an app calls it with the app's values, as it calls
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
| `container_app_backup_database` | dict | `source` (name of a source), `paths` (where the database may be inside it) and `table` (one it must have). | `{}` |

## What a backup is

`<folder>/<time in UTC>`, for example `20260131T043000Z`, with one folder for each source, `host/`, and `backup.json`
(when it was made, the app's image, sizes, how long the app was stopped, where each folder came from). Each one is
complete by itself; a file that did not change is stored once and shown in every backup (a hard link), so a day costs
only what changed. It also means that a damaged spot on the disk damages that file in every backup: a second copy in
another place is a separate step.

**Not in a backup:** what lies behind a linked folder (the link is kept, not its content), anything outside the listed
sources, and the backup program's own settings and state. A link on the way to the database stops the run.

## How a run works

1. It stops at once when nothing is mounted on the mount point, or when the copy would leave too little room. The room
   is counted from the files rsync would write, also those with nothing but a new owner or mode.
2. It copies everything but the database while the app runs. This is the long part.
3. It stops the app, copies again (only what changed since, and always the database), and starts the app.
4. SQLite checks a copy of the copied database. Only then does the folder get its name; until then it is called
   `.unfinished-...` and does not count.
5. It removes the backups that are too old. A run that failed removes nothing.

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
- `check_last_run`, last: it fails when the run before this one had failed or was more than 36 hours ago.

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
