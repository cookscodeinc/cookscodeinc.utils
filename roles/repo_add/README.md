# Repository Add (`repo_add`)

**repo_add** is a generic utility role designed to safely manage cross-platform repositories. It dynamically configures native repository definitions across Debian, Red Hat, and Arch Linux systems using modern package management standards.

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| **`repo_add_id`** | string | Unique shorthand identifier used for the repository filename and configuration block headers. | **Required** |
| **`repo_add_name`** | string | Descriptive, human-readable name assigned to the repository. | **Required** |
| **`repo_add_enabled`** | boolean | Determines whether the repository index is actively checked by the system package manager. | `true` |
| **`repo_add_state`** | string | Repository lifecycle state. Choices: `present`, `absent`. | `present` |
| **`repo_add_debian_types`** | string | Package types for Debian/Ubuntu repositories (e.g., `deb`, `deb-src`). | `deb` |
| **`repo_add_debian_legacy_apt`** | boolean / null | Control APT repository format. Choices: `true` (legacy `.list`), `false` (Deb822 `.sources`), `null` (automatic detection). | `null` |
| **`repo_add_debian_uris`** | string | Base distribution package download URL for Debian/Ubuntu systems. | `""` |
| **`repo_add_debian_suites`** | string | Distribution release codename (e.g., `bookworm`, `jammy`) or `/` for a flat repository. | `""` |
| **`repo_add_debian_components`** | string | Repository sections to track (e.g., `main`, `contrib`, `stable`). | `""` |
| **`repo_add_debian_signed_by`** | string | HTTPS URL or local file path pointing to the repository's cryptographic signing key. | `""` |
| **`repo_add_debian_key_format`** | string | Debian APT signing key output format. Choices: `asc` (ASCII-armored), `gpg` (binary keyring). Converts downloaded keys when necessary. | `asc` |
| **`repo_add_redhat_baseurl`** | string | Upstream mirror URL pointing to the standard RPM package directory tree. | `""` |
| **`repo_add_redhat_gpgkey`** | string | HTTPS URL or local file path pointing to the repository's cryptographic GPG verification key. | `""` |
| **`repo_add_arch_sig_level`** | string | Cryptographic signature trust and verification requirements for the Arch Linux pacman repository. Empty means `Required DatabaseOptional`: only signed packages. | `""` |
| **`repo_add_arch_server`** | string | Remote server URL hosting package databases for Arch Linux pacman configuration. Required there for `present`. | `""` |

## Supported Topologies

The utility interprets the underlying target operating system using Ansible system facts and executes the corresponding platform-specific implementation:

* **Debian / Ubuntu:** Provisions decoupled, modern DEB822 source sheets under `/etc/apt/sources.list.d/` and dynamically tracks GPG signatures in `/etc/apt/keyrings/`.
* **Red Hat / Enterprise Linux:** Renders standardized `.repo` files compatible with `dnf`/`yum` inside `/etc/yum.repos.d/`.
* **Arch Linux:** Writes the repository to a file of its own, `/etc/pacman.d/custom/<repo_add_id>.conf`, and lets pacman read that folder with one `Include` line at the end of `/etc/pacman.conf`.

## A machine that already has the repository

**Debian / Ubuntu.** apt reads no sources at all while two entries of one repository name different keys or options
("Conflicting values set for option Signed-By", "The list of sources could not be read"). One entry too many, and nothing
can be installed or updated on that machine any more. So before the role changes anything, it looks for other entries of the
repository in `/etc/apt/sources.list` and in the `.list` and `.sources` files of `/etc/apt/sources.list.d`. It reads the
files itself and does not ask apt. The first row that fits counts:

| The other entry | What the role does |
| :--- | :--- |
| Is in a file with nothing but entries of this repository, and gives nothing that the role's own entry does not give | Puts the file aside as `FILE.save`, which apt passes over; the role's own entry takes its place. |
| Is in a file with entries of other repositories, or in `/etc/apt/sources.list`, and contradicts the role's own | Stops before the first change and names the file and the line. Take that entry out of the file and run the role again. |
| Names another component or another architecture, and contradicts the role's own | The same: whatever uses it would lose it. |
| Stands in one of those places or names more, and does not contradict the role's own | Leaves it alone. apt reads both and says that the repository is "configured multiple times". |

- An entry of the same address with another suite is another repository and stays. Another component is not: apt compares the
  address and the suite. `http` or `https`, a user name in the address and a missing `/` at its end make no difference.
- An entry without a key contradicts the role's own only when apt reads it later. apt reads `/etc/apt/sources.list` first and
  then the files of the folder by name. An entry with `Enabled: no` contradicts nothing.
- **Putting the file aside is the default and has no switch.** It stops no service and removes no package, the file is kept,
  and the role undoes it when its own entry does not work. A stop instead would leave a broken machine broken, and would
  stop on every machine on which a vendor's package has written an entry of its own.
- **When it does not work, the machine is as it was.** When the key or the address fails, or the server is silent although apt
  had read the repository before, the other entry, the role's own files and what apt had read are put back, and the run
  stops with the reason. That holds for a new key or address of the role's own entry too, without any other entry. It does
  not hold for a run that is cut off in the middle: the other entry is `FILE.save` then, and a later failure names it. Copies
  of the role's own files can be left by such a run (`<repo_add_id>.sources.NUMBER.DATE~`); apt passes over them. The packages
  that the role needs and the folder `/etc/apt/keyrings`, with the mode 0755, stay in any case.
- Where one of the role's own files is a link, a run that comes through puts a file in its place; a run that fails leaves
  the link, and the file it leads to, as they were.
- An entry that names no architecture gives every architecture of the machine; the role's gives one. On a machine with a
  second one (`dpkg --print-foreign-architectures`) the run says so, and does not stop.
- A `deb-src` line in a file that is put aside goes with it: the role's entry gives source packages only when
  `repo_add_debian_types` asks for them. An older `FILE.save` is never overwritten: it becomes `FILE.save.~1~`, and so on.
- `repo_add_state: absent` leaves every `*.save` where it is, neither back in place nor removed: it is the machine's file.
  To use such an entry again, give the file its old name after the role's own entry is gone.
- Two calls of the role with two values of `repo_add_id` for one repository take the entry from each other in every run.
- **A machine on which apt reads nothing any more**, because both entries are there already, is repaired by the next run,
  with `repo_add_state: absent` too. The other entry then stays aside even when the repository cannot be read.
- The other entry's key file stays where it is. Only a key file that the role writes itself, under the same name, is put
  aside with the entry (`FILE.save`).
- Some packages write an entry of their own when they are installed or upgraded. The role cannot see that before it
  happens: the next run puts that entry aside, and until then apt may read nothing.
- The role's own file (`<repo_add_id>.sources`) belongs to the role. Where somebody added another repository to it, the run
  stops and names the line, because that entry would be lost.
- The package lists are read when the entry or the key changed, and also when the entry is there and apt has not read the
  repository yet, for example because the run that wrote it was cut off.

**Red Hat / Enterprise Linux.** The role does not look for other entries: dnf reads each `.repo` file for itself. The same
address under two names is only read twice. The same name in two files is a warning, and the first one counts.

**Arch Linux.** pacman wants each repository's name once. Where `/etc/pacman.conf` or another file of
`/etc/pacman.d/custom` has a section `[<repo_add_id>]` already, the run stops before the first change and names the file and
the line. It does not look into files that `/etc/pacman.conf` includes from elsewhere.

- pacman takes a package from the first repository that has it. The `Include` line stands at the end of `/etc/pacman.conf`,
  so the distribution's repositories come first. A line that is there already stays where it is.
- `repo_add_state: absent` takes the line out with the last file of the folder.
- An entry there has no switch: `repo_add_enabled` changes nothing.
- Without `repo_add_arch_sig_level` the entry says `Required DatabaseOptional`: pacman takes signed packages only. The
  repository's key has to be in pacman's keyring before that (`pacman-key`); the role does not bring it. Packages that
  nobody signed are taken only where you ask for it, with `Optional TrustAll`.
- Without `repo_add_arch_server` the run stops before the first change.

## Example Playbooks

### 1. Adding a Debian/Ubuntu Repository (e.g., Docker CE)

```yaml
- name: Install Remote Package Repositories
  hosts: debian_nodes
  become: true
  tasks:
    - name: Dynamically Provision Docker CE Repository
      ansible.builtin.include_role:
        name: cookscodeinc.utils.repo_add
      vars:
        repo_add_id: "docker-ce"
        repo_add_name: "Docker Community Edition"
        repo_add_debian_uris: "https://docker.com"
        repo_add_debian_suites: "{{ ansible_distribution_release }}"
        repo_add_debian_components: "stable"
        repo_add_debian_signed_by: "https://docker.com/gpg"
```

### 2. Adding a Red Hat Enterprise Linux Repository

```yaml
- name: Install Remote Package Repositories
  hosts: rhel_nodes
  become: true
  tasks:
    - name: Dynamically Provision Rocky Linux BaseOS Repository
      ansible.builtin.include_role:
        name: cookscodeinc.utils.repo_add
      vars:
        repo_add_id: "rocky-baseos"
        repo_add_name: "Rocky Linux BaseOS Upstream Mirror"
        repo_add_redhat_baseurl: "https://rockylinux.org"
        repo_add_redhat_gpgkey: "https://rockylinux.org"
```

### 3. Adding an Arch Linux Repository

```yaml
- name: Install Remote Package Repositories
  hosts: arch_nodes
  become: true
  tasks:
    - name: Add the Example Repository
      ansible.builtin.include_role:
        name: cookscodeinc.utils.repo_add
      vars:
        repo_add_id: "example"
        repo_add_name: "Example"
        repo_add_arch_server: "https://packages.example.com/$repo/os/$arch"
        repo_add_arch_sig_level: "Required DatabaseOptional"
```

### 4. Decommissioning / Removing a Repository Completely

```yaml
- name: Purge Obsolete Infrastructure Repositories
  hosts: all
  become: true
  tasks:
    - name: Safely Delete Legacy Repository Definitions and Tracking Keys
      ansible.builtin.include_role:
        name: cookscodeinc.utils.repo_add
      vars:
        repo_add_id: "legacy-custom-repo"
        repo_add_name: "Obsolete Share Point"
        repo_add_state: "absent"
```

---

## Author Information

Maintained by **Jared W. Cook** as a central component of the automation infrastructure layout.
