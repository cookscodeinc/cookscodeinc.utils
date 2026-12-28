# Container app backup

A full backup every night of one app that runs in Docker Compose, and the proof that it can be restored.

**What happens every night, in this order:**

1. Everything the app has is copied to the backup disk while the app runs. This is the long part, and nobody notices it.
2. The app is stopped.
3. Only what changed since step 1 is copied again, and always the whole database. Now the copy is exact.
4. The app is started again. **It is down for steps 2 to 4 only.** [How long that is](#how-long-the-app-is-down) depends
   on how many files it has, how big its database is and how fast the disks are. The copy in step 3 has a time limit
   (30 minutes unless you change it): after it the copy is given up and the app is started. Only a Docker that does not
   work itself can keep the app down longer; then the start is tried every minute until it succeeds.
5. The copied database is checked. Only then does the copy count as a backup and get its name, the date and time.
6. Backups that are too old are removed. The three newest always stay, and a night that failed removes nothing.

If anything goes wrong on the way, the app is started again and the older backups stay as they are. If something could
not be copied because it lies behind a link to another place, the run says so.

The role holds nothing about one app: the role that deploys an app calls it with the app's values, as it calls
`cookscodeinc.utils.container_engine`. Users: `cookscodeinc.docker.forgejo` and `cookscodeinc.docker.vikunja`.

The host needs systemd 244 or newer, Python 3.9 or newer, Docker with Compose v2, and a backup disk with hard links and
exact file times (ext4, xfs, btrfs). The role checks the versions of the first two, and refuses another engine than
Docker, before it changes anything. The app's database is SQLite, or a PostgreSQL data folder inside the app's
container (`engine: "postgres"` in `container_app_backup_database`: the folder is copied whole while the app is
stopped and checked only for `PG_VERSION` and `global/pg_control`; restore it with the same PostgreSQL major
version). A source may name files that are never copied (`exclude`), for keys kept elsewhere, and
`container_app_backup_expected_lines` makes sure by digest that those keys are the ones in use. With
`container_app_backup_hold: "pause"` the container is frozen for the copy instead of stopped, so containers that
share its network stay joined to it. A run that finds it paused by somebody else fails and leaves it so. The role
installs rsync.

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
| `container_app_backup_dir` | path | Folder that holds this app's backups. A folder of its own: the role closes it to every account but root, so it refuses one that holds other things or another app's backups. An empty folder is taken over, whoever made it. | `""` |
| `container_app_backup_mount_point` | str | Mount point of the backup disk. A run refuses while nothing is mounted there, so a missing disk never fills the system disk. Empty: no check. | `""` |
| `container_app_backup_time` | str | Time of day of the run, `HH:MM`, by the host's own clock and time zone (`timedatectl` shows it). | `"04:30"` |
| `container_app_backup_keep_days` | int | Days a backup is kept. The three newest always stay. | `14` |
| `container_app_backup_min_free_gib` | int | GiB that must stay free on the backup disk after a run. | `20` |
| `container_app_backup_container_engine` | str | The engine that runs the app. Only `docker` works; an app's role that has a choice passes it, and another engine is refused before anything is changed. | `"docker"` |
| `container_app_backup_project` | path | Folder of the app's Compose file. | `""` |
| `container_app_backup_service` | str | The app's service in that file (one container). | `""` |
| `container_app_backup_answers_url` | str | Address that answers with a good status when the app runs. | `""` |
| `container_app_backup_hold` | str | `stop`: the container is stopped and started. `pause`: its processes are frozen, its network and the containers that share it stay, and the run checks that they are joined. | `"stop"` |
| `container_app_backup_expected_lines` | list | Lines the app's files must hold, as `path` and `sha256` of the line: keys kept elsewhere. Checked before installing and before every run. | `[]` |
| `container_app_backup_stop_seconds` | int | Seconds the app gets to stop by itself. | `120` |
| `container_app_backup_longest_stop_minutes` | int | Longest time a backup may keep the app stopped. After it the copy is ended, the app is started and the run fails. | `30` |
| `container_app_backup_sources` | list | The folders the app writes: `name` (folder in the backup) and `path` or `volume` (a Docker volume). Copied while the app is stopped. | `[]` |
| `container_app_backup_host_paths` | list | Settings and state of the app's helpers on the host, paths or patterns. Kept under `host/`, copied while the app runs. | `[]` |
| `container_app_backup_accepted_links` | list | Links that lead out of everything that is copied and that you accept as a gap: full paths on the host, exactly as a run prints them, no patterns. Any other makes the proof fail. | `[]` |
| `container_app_backup_database` | dict | `source` (name of a source), `paths` (where the database may be inside it) and `table` (one it must have). | `{}` |

## How long the app is down

From the stop until it answers again. The copy in between looks at every file once more, makes a hard link for each one
that did not change, and copies the database whole. So the number of files counts, not only what changed. For scale:
100,000 unchanged files took about 15 seconds on fast disks. A slow backup disk, or a database of several GB, makes it
minutes.

You do not have to guess: every backup writes down its own number, `stopped_seconds` in its `backup.json`.

```bash
sudo grep stopped_seconds /mnt/backup-disk/example/*/backup.json
```

`container_app_backup_longest_stop_minutes` must be longer than that. A run that needs more ends without a backup, every
night, and says so.

## What a backup is

`<folder>/<time in UTC>`, for example `20260131T043000Z`, with one folder for each source, `host/`, and `backup.json`
(when it was made, the app's image, sizes, how long the app was stopped, where each folder came from). Each one is
complete by itself; a file that did not change is stored once and shown in every backup (a hard link), so a day costs
only what changed. It also means that a damaged spot on the disk damages that file in every backup: a second copy in
another place is a separate step.

**Not in a backup:** what lies behind a link that leads out of everything listed (the link is kept, not its content),
anything outside the listed folders, and the backup program's own settings and state. A listed host path that is itself
such a link counts too. A run never hides such a gap: it prints a line for each of these links and writes them into
`backup.json` (`links_outside`), and the proof fails until it is settled. The nightly run itself does not fail for it.
Three ways to settle one:

- put the real folder in the link's place, or mount it there (a mounted folder is copied, a linked one is not);
- have the target backed up as a source of its own;
- accept the gap: list the link in `container_app_backup_accepted_links`. The path must be the one the run printed,
  letter for letter; `*` and other patterns mean nothing there. Only the link's own path is compared: when an accepted
  link leads somewhere else later, it stays accepted.

A link that an app made inside its container can be listed although nothing is missing, because its target is a path of
the container; accept those. A link on the way to the database stops the run.

## What stops a run, and what starts the app again

A run stops before it touches the app when nothing is mounted on the mount point, or when the copy would leave too
little room. The room is counted from the files rsync would write, also those with nothing but a new owner or mode, and
the database counts twice, because SQLite checks a copy of its own. Until a backup is complete its folder is called
`.unfinished-...`.

While nothing is mounted on the mount point, the role itself stops as well, before it changes anything, and says what to
do. A play that includes it then ends there. That is on purpose: otherwise nobody would hear that no backups are made.
It stops in the same way, before its first change, for a backup folder that this app cannot have: one that holds other
things or another app's backups. A backup that works then stays as it is.

An empty folder that you made yourself is fine: the role makes it root's alone and touches nothing above it. An account
that owns the folder above can still move it away. A run then fails, and `status` shows it: it writes only into a folder
that is root's alone and was prepared for this app.

The app is started again whatever happens: when a copy fails or takes too long, when the run is stopped or killed
(`ExecStopPost`), and at the next boot when the host went down in between. When the start itself fails, for example
because Docker is down, `<unit>-start-again.service` tries again every minute until the app runs. A container that was
stopped before the backup is copied as it is and stays stopped. The program only stops and starts the container that
exists: it never creates one and never pulls an image.

## The proof

An app's role proves its backup with the entry point `prove_restore`. It makes a backup now, restores it into
`<folder>/.stand-in`, compares every file by checksum, runs the app's own proof, removes the stand-in in every case, and
says what was proven. At the end it fails when the new backup has a gap nobody accepted, and when the run before this one
had failed or was more than 36 hours ago. So after a failed night the proof fails once although its own backup is good:
run it once more. It needs as much room as the data itself, for that time.

```yaml
# roles/example/tasks/backup_accept.yml
- name: Prove the backup of Example
  ansible.builtin.include_role:
    name: cookscodeinc.utils.container_app_backup
    tasks_from: prove_restore
  vars:
    container_app_backup_app: "Example"
    container_app_backup_unit: "example-backup"
    container_app_backup_dir: "/mnt/backup-disk/example"
    container_app_backup_proof: "backup/proof.yml"

# roles/example/tasks/backup/proof.yml: runs between the restore and the removal
- name: Let the running version open the restored database
  ansible.builtin.include_role:
    name: cookscodeinc.utils.container_app_backup
    tasks_from: run_without_network
  vars:
    container_app_backup_run_image: "{{ container_app_backup_restored.image_id }}"
    container_app_backup_run_user: "1000:1000"
    container_app_backup_run_volume: "{{ container_app_backup_restored.path }}/data:/var/lib/example"
    container_app_backup_run_command: ["example", "check-database"]
```

| Variable of `prove_restore` | Type | Description |
| :--- | :--- | :--- |
| `container_app_backup_app`, `container_app_backup_unit`, `container_app_backup_dir` | | As above. |
| `container_app_backup_proof` | str | The app's own proof: a task file in the `tasks` folder of the role that includes this one. Files of that role are found by their name, for example `lookup('ansible.builtin.file', 'my_check.py')`. |

The proof finds the restored copy in the fact `container_app_backup_restored`: `name` of the backup, `path` of the
stand-in (one folder for each source), `database` (its file), `live` (where each source is on the host, for looking
only), and `image` and `image_id` of the app's container.

`run_without_network` lets an image work on one folder and on nothing else: no network, no rights, no other folder of the
host. It is for any copy that must not reach the live app.

| Variable of `run_without_network` | Type | Description | Default |
| :--- | :--- | :--- | :--- |
| `container_app_backup_run_image` | str | The image, by name or by ID. Required. | `""` |
| `container_app_backup_run_user` | str | Account inside the container, `uid:gid`. Required. | `""` |
| `container_app_backup_run_volume` | str | The one folder it gets, `host:container`, `:ro` at the end for read-only. Required. | `""` |
| `container_app_backup_run_command` | list | The program to run instead of the image's own, and its arguments. Required. | `[]` |
| `container_app_backup_run_environment` | dict | Environment variables for it. | `{}` |
| `container_app_backup_run_stdin` | str | Text for its standard input. | `""` |

`container_app_backup_run_environment` is not for secrets: its values stand on the command line of `docker`, so the
process list shows them while it runs, and Ansible prints them when the task fails.

## How to see that it worked

```bash
systemctl list-timers example-backup.timer                                                       # the next and the last run
sudo python3 -I /opt/example-backup/backup.py status /etc/example-backup/config.json             # how the last run went
journalctl -u example-backup                                                                     # what it said
```

`status` begins with the two answers that matter: `newest_backup_hours_old`, the age of the newest finished backup (more
than about 25 means that a night is missing, whatever the reason), and `last_run_failed`. `null` in the first means that
no finished backup is in the folder: none was made yet, or the backup disk is not mounted. `last_run_failed` can still be
`false` then, because it is about the last run and not about the disk. **Nobody is told by itself when the backups stop
being made:** look at these two, or run the proof, which fails then.

A run of the role also shows the time of the next backup each time it installs or checks the timer.

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.
