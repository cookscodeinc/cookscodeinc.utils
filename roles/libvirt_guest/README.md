# Libvirt guest utility role

Preflight a new dedicated Ubuntu 22.04 or 24.04 amd64 cloud guest on a Debian-family
KVM host. Requires existing libvirt, QEMU, virt-install, cloud-init seed ISO
support and a verified Ubuntu QCOW2 image. Package installation belongs
in the package collection. Creation refuses name and storage collisions. The separate inspect and
teardown actions support retirement of a stopped disposable fixture on
an exclusive isolated KVM lab. Neither action adopts or boots a guest.
Teardown of a guest that has a network removes it with its disk: see
[Remove a VM completely](#remove-a-vm-completely).

## Role Variables

| Variable | Default | Description |
| --- | --- | --- |
| `libvirt_guest_state` | `"present"` | Present, inspect, teardown or boot, started, stopped, restarted. |
| `libvirt_guest_connected_lifecycle_approved` | bool | Explicit scope for connected start, stop or restart under the approved host transaction. | `false` |
| `libvirt_guest_connected_transport_unit` | str | Existing restricted unit basename for socket and service shutdown checks. | `""` |
| `libvirt_guest_expected_uuid` | `""` | Reviewed guest UUID for inspect, teardown or boot. |
| `libvirt_guest_expected_host_uuid` | `""` | Reviewed isolated lab product UUID. |
| `libvirt_guest_expected_network_uuid` | `""` | UUID of `libvirt_guest_network`, needed to remove a guest that has a network. |
| `libvirt_guest_teardown_approved` | `false` | Explicitly authorize scoped retirement, or the removal of a guest that has a network. |
| `libvirt_guest_boot_approved` | `false` | Explicitly authorize a bounded disconnected boot and shutdown. |
| `libvirt_guest_boot_timeout` | `300` | Serial observation timeout (30–600 seconds). |
| `libvirt_guest_shutdown_timeout` | `90` | Graceful shutdown timeout (15–180 seconds). |
| `libvirt_guest_debug` | `false` | Show non-sensitive plan details. |
| `libvirt_guest_create_approved` | `false` | Explicitly authorize creating a new guest; false runs preflight only. |
| `libvirt_guest_define_only` | `false` | Prepare and register a stopped networkless guest; incompatible with nested virtualization or a named network. |
| `libvirt_guest_uuid` | `""` | UUID of a new Ubuntu guest; empty lets libvirt pick one. |
| `libvirt_guest_name` | `"vm-sandbox-test"` | Unique guest name beginning with `libvirt_guest_name_prefix`. |
| `libvirt_guest_image_path` | `""` | Existing root-owned verified standalone QCOW2 cloud image under /var/lib/libvirt/images. |
| `libvirt_guest_image_sha256` | `""` | Expected SHA-256 digest from verified image provenance. |
| `libvirt_guest_ssh_public_key` | `""` | Dedicated fixture Ed25519 public key, without a comment. |
| `libvirt_guest_name_prefix` | `"vm-"` | What the guest's name must begin with; may be empty. |
| `libvirt_guest_network_prefix` | `"vm-"` | What the name of a `libvirt_network` network must begin with; may be empty. |
| `libvirt_guest_guard_label` | `""` | A word for the comments in a Windows guest's setup script. |
| `libvirt_guest_max_vcpus` | `8` | The most processors of a guest. |
| `libvirt_guest_max_memory_mib` | `32768` | The most memory of a guest. |
| `libvirt_guest_max_disk_gib` | `128` | The largest disk of a guest. |
| `libvirt_guest_user` | `"fixture-admin"` | Administrator made in a new Ubuntu guest. |
| `libvirt_guest_network_from_caller` | `false` | `true`: `libvirt_guest_network` was prepared by the caller, who answers for what it reaches: see [A network of the caller](#a-network-of-the-caller). |
| `libvirt_guest_mac` | `""` | Only on a network of the caller, and then needed: the MAC address, `52:54:00:xx:xx:xx`. |
| `libvirt_guest_address` | `""` | The same: the address with its prefix length, such as `192.0.2.10/24`. |
| `libvirt_guest_gateway` | `""` | The same: the gateway; empty for a network that leads nowhere. |
| `libvirt_guest_name_servers` | `[]` | The same: the name servers; empty for none. |
| `libvirt_guest_proxy` | `""` | Only on a network of the caller: the web proxy of the new guest, `http://ADDRESS:PORT`. The first start writes it for apt (`/etc/apt/apt.conf.d/90cookscodeinc-proxy`) and for other programs (`/etc/environment`). |
| `libvirt_guest_network` | `""` | Existing dedicated non-forwarding libvirt network; empty creates a guest without networking. |
| `libvirt_guest_vcpus` | `2` | Virtual CPU count. |
| `libvirt_guest_memory_mib` | `4096` | Memory allocation in MiB. A new guest takes 2048 to 32768 (Windows: at least 4096); the host's free memory is not checked at creation. |
| `libvirt_guest_disk_gib` | `32` | Guest virtual disk size in GiB. |
| `libvirt_guest_ubuntu_version` | `"24.04"` | Ubuntu LTS variant matching the verified image. |
| `libvirt_guest_stop_on_reboot` | `false` | Stop an ordinary connected guest on reboot; no automatic restart. |
| `libvirt_guest_nested_virtualization` | `false` | Trusted nested hypervisor lab only. |
| `libvirt_guest_os` | `"ubuntu"` | `ubuntu` (cloud image + cloud-init) or `windows` (installed from ISOs). |
| `libvirt_guest_install_isos` | `[]` | Windows only: the Windows ISO, then the VirtIO driver ISO. Attached in place, read-only and without relabelling (no copy in the guest directory), so keep them while the guest exists. |
| `libvirt_guest_windows_admin_password` | `""` | Windows only: local Administrator password (Vault; never logged). |
| `libvirt_guest_windows_openssh_msi` | `""` | Windows only: the official Win32-OpenSSH MSI on the host. |
| `libvirt_guest_windows_openssh_msi_sha256` | `""` | Windows only: pinned SHA-256 of that MSI. |
| `libvirt_guest_windows_proxy` | `""` | Windows only: `http://address:port` of the egress proxy for updates. |
| `libvirt_guest_windows_image_name` | `"Windows 11 Pro"` | Windows only: the edition installed (image name in the ISO's `install.wim`), for example `Windows 11 Enterprise Evaluation`. |
| `libvirt_guest_windows_product_key` | Microsoft's generic Windows 11 Pro key | Windows only: the key in the answer file; it selects the edition and does not activate. Empty for evaluation media (no key written). |
| `libvirt_guest_windows_boot_keys` | `30` | Windows only: seconds of Enter presses after the guest starts, answering the ISO's "Press any key to boot from CD or DVD" prompt so Setup boots with no one at the console (`tasks/state/windows_installer_boot.yml`). |
| `libvirt_guest_windows_unstarted_bytes` | `268435456` | Windows only: an existing guest whose disk holds less than this (256 MiB) never started Setup; `state/windows_installer_boot.yml` resets it and answers the prompt. A guest with Windows installed is never touched. |
| `libvirt_guest_windows_extra_public_keys` | `[]` | Windows only: more ssh-ed25519 public keys for the Administrator's SSH login (e.g. an agent's own key), written at install beside `libvirt_guest_ssh_public_key`. The SSH session cannot add keys to `administrators_authorized_keys` later. |
| `libvirt_guest_windows_prevent_device_encryption` | `false` | Windows only: stop Windows 11 from encrypting C: with BitLocker by itself (it does on a guest with a TPM and Secure Boot), so the host can read and repair the disk (`state/windows_oobe_repair.yml`). |
| `libvirt_guest_windows_reinstall_approved` | `false` | Windows only: lets `state/windows_reinstall.yml` delete an existing guest's disk and answer file ISO and make them again, so the next boot reinstalls Windows from scratch. Needs `libvirt_guest_expected_uuid` and `libvirt_guest_windows_ssh_host`; refuses while the guest answers SSH. Give it with `-e` on the run that should do it. |
| `libvirt_guest_windows_ssh_host` | `""` | Windows only: the guest's SSH address for `state/windows_oobe_repair.yml`, which repairs an installed guest whose out-of-box setup waits at the console (SSH down, saved answer file missing the locale settings): shut down, locale added to the saved file with libguestfs, started; a libguestfs error stops the play with its message. Required by that file. |
| `libvirt_guest_windows_ssh_port` | `22` | Windows only: the guest's SSH port checked by the out-of-box repair. |
| `libvirt_guest_windows_ssh_probe_seconds` | `20` | Windows only: how long the out-of-box repair waits for SSH before it looks at the guest's disk. |
| `libvirt_guest_windows_shutdown_seconds` | `120` | Windows only: how long the out-of-box repair waits for a shutdown before it powers the guest off (out-of-box setup holds no user data). |
| `libvirt_guest_windows_repair_install_tools` | `true` | Windows only: install the libguestfs Python bindings (`python3-guestfs`; `python3-libguestfs` on RHEL) on the host for the out-of-box repair. |
| `libvirt_guest_resize_host` | `""` | Resize: host that runs libvirt, when the play runs on the guest itself; empty for this host. |
| `libvirt_guest_resize_idle_command` | `[]` | Resize: command in the guest that prints nothing when the guest has no work; empty to not wait. |
| `libvirt_guest_resize_idle_timeout` | `1800` | Resize: seconds to wait for a guest without work; after that nothing is stopped or changed. |
| `libvirt_guest_resize_units` | `[]` | Resize: services in the guest to stop and disable before it shuts down. |
| `libvirt_guest_resize_restart_units` | `true` | Resize: start and enable those services again after the resize. |
| `libvirt_guest_resize_start` | `false` | Resize: start a guest that was found off. |
| `libvirt_guest_resize_reserve_mib` | `8192` | Resize: memory in MiB the host must keep beside the guest's new size. |
| `libvirt_guest_resize_boot_timeout` | `240` | Resize: seconds the guest may take to answer again after it started. |
| `libvirt_guest_resize_cpu_memory` | `true` | Resize: `false` leaves the vCPUs and memory as they are, so the guest is never shut down. |
| `libvirt_guest_resize_disk_gib` | `0` | Resize: the disk's new size in GiB, never a smaller one; `0` leaves the disk alone. |
| `libvirt_guest_resize_disk_reserve_gib` | `32` | Resize: room in GiB the disk's file system must keep when the guest has filled its whole disk. |
| `libvirt_guest_resize_in_guest` | `true` | Resize: `false` does nothing inside the guest and does not wait for it; an Ubuntu cloud image takes a larger disk into use at its next start. |
| `libvirt_guest_resize_guest_command` | `[]` | Resize: command on the libvirt host that runs a program as root in the guest, when the play does not run on the guest. |

Provide a dedicated fixture public key, never the private key. The guest
administrator has passwordless sudo only inside the disposable guest.
An empty network setting creates a guest without network connectivity.
A named network must be created by the dedicated network role in the
same play and its live firewall guard and network XML must match the
recorded evidence. Static guest addressing has no default route or DNS.
Non-forwarding does not prove isolation. No network is modified here.
Package downloads require separately approved restricted access or offline
staging. Do not connect an agent or provider credentials before the
network and containment tests pass. Preserve console recovery and
use an approved snapshot/cleanup procedure. The role never starts a
model, deploys Desktop Commander or grants the current agent libvirt access.

## A network of the caller

By default a guest is made only on a guarded network of `cookscodeinc.utils.libvirt_network` that leads nowhere. With
`libvirt_guest_network_from_caller: true` a role that prepares its own network (its bridge, its firewall, its way to the
internet) can use this one for the guest: the guard is not asked for, and address, gateway, name servers, web proxy and MAC
address are settings. RSA, ECDSA and security keys are taken, the least memory is 1024 MiB, the least disk is the image's own size, and
the guest gets its name as host name. Making such a guest needs `libvirt_guest_uuid` and the host's lifecycle lock
(`cookscodeinc.utils.libvirt_network`, `lifecycle_lock_take`; hand on `libvirt_network_lock_run`). Its UUID is also written
into `guest-uuid` in its folder before the disk is made: it says whose folder it is when a run breaks off. The removal takes
the same settings.

## Windows guests

With `libvirt_guest_os: windows` the role creates a Windows 11 guest on a dedicated network prepared by
`cookscodeinc.utils.libvirt_network` in the same play (the Ubuntu inputs `libvirt_guest_image_path`,
`libvirt_guest_image_sha256` and `libvirt_guest_ubuntu_version` are not used):

1. Checks: name of at most 15 characters (the Windows computer name), at least 4096 MiB and 64 GiB, both ISOs
   root-owned regular files under `/var/lib/libvirt/images` or `/var/lib/quickemu` (for example from
   `cookscodeinc.pkgs.quickemu`, `quickemu_guests`), the OpenSSH MSI matching its pinned SHA-256, `swtpm` and the
   OVMF Secure Boot firmware on the host, `win11` known to virt-install.
2. The guest directory gets a blank disk, copies of both ISOs and an answer-file ISO (label `UNATTEND`, root only)
   holding `autounattend.xml`, `setup.ps1`, `openssh.msi` and the SSH key.
3. virt-install starts the install with UEFI Secure Boot, a software TPM 2.0, SATA disks, an e1000e network card on
   the dedicated network with its fixed MAC, and a SPICE display on `127.0.0.1` (connect from the host:
   `virt-viewer win-guest`). Nothing waits for Windows to finish installing.
4. Windows installs itself: UEFI layout, Windows 11 Pro (Microsoft's generic installation key: edition only, not
   activated), static address `guest/prefix` from the network role with no default route and no DNS, local
   Administrator with the password from the Vault.
5. At first logon `setup.ps1` installs OpenSSH Server with that SSH key as the Administrator's authorized key, and
   points Windows Update and Defender at `libvirt_guest_windows_proxy` (the egress proxy on the bridge, which
   allows only the update sites). The log is `C:\cookscodeinc-setup.log`.

The guest is reached over SSH only, through the network guard like every other guarded VM. Retirement (`inspect`,
`teardown`) and the connected lifecycle stay for the networkless and Ubuntu fixtures they were written for.

## CPU and release policy

Select the same Ubuntu version when preparing the source image and
creating the guest. Ubuntu 24.04 remains the default. The CPU policy
explicitly disables the host vendor's virtualization feature (AMD SVM
or Intel VMX) for ordinary fixtures. Nested virtualization requires an
explicit opt-in and an already enabled host KVM nesting parameter.
The role does not modify host kernel modules. Verify the actual guest
CPU features and KVM execution before using a nested lab. This policy
is not a substitute for device and network isolation. Live CPU-policy
acceptance on supported hosts remains required.

## Prepared disk acceptance

After copying and expanding the verified source image, the role checks
the new disk before rendering the boot configuration or starting a guest.
The destination must be a root-owned regular file, not a symbolic link,
with one hard link and a distinct device or inode from the source.
Group and other write permissions are rejected. The resulting QCOW2
image must have the exact requested virtual capacity, no backing image,
no external data file and no encryption. These are pre-start disk checks,
not a complete storage isolation or lifecycle guarantee. On failure, the
partially created directory is retained for operator inspection.

For a networkless boot fixture, retain the default empty
`libvirt_guest_network`. A dedicated public key is still required by the
creation interface, but SSH cannot work without a virtual network device.
Use reviewed console boot evidence rather than enabling a default network
or weakening the password policy. Full Linux boot, clean shutdown and
management-channel acceptance remain separate tests. No actual agent
execution is authorized by these disk checks.


## Deferred networkless boot

Set `libvirt_guest_define_only: true` and retain an empty network and
disabled nested virtualization. The default creation approval remains
false. When explicitly approved, the role prepares the independent disk,
creates an offline cloud initialization seed, generates the XML with
virt-install in dry-run mode, checks identity and devices, validates the
installed Libvirt schema, and registers the domain without starting it.
It checks the actual inactive definition, stopped state and absence of
autostart. The separate seed requires cloud-localds from cloud-image-utils.
The definition preflight checks virt-xml-validate, its xmllint dependency
(libxml2-utils), and the installed domain schema before preparing storage.
Install these through the separate Libvirt package role, not this utility.

A subsequent boot requires its own approval and fresh identity, device,
network and resource validation. This mode does not establish full Linux
boot, runtime isolation or safe worker execution. On failure, preserve
the newly reserved fixture for review; do not automatically overwrite,
start, delete or adopt it. Existing normal creation behavior is unchanged.


## Disposable retirement

Use the inspect state first with the reviewed guest and lab UUIDs. It
reports the stopped fixture's device inventory without modifying it.
Teardown additionally requires explicit approval and an exclusive KVM
lab with no active internal networks, gateway routes, other domains,
autostart or snapshots. Run only with exclusive management of that lab;
do not run concurrent hypervisor or storage operations. The saved XML,
registered UUID, disk paths, exact file set and root-owned regular file
identities must match. The role undefines only that domain, then removes
only its five known fixture files and directory. It never uses recursive
deletion, removes shared source images, changes networks, or starts a VM.
An already absent fixture is unchanged. Incomplete or foreign fixtures
fail closed. Use a subsequent approved present run to rebuild. No live
retirement has been established by the synthetic tests.


## Bounded disconnected boot acceptance

The boot state requires the reviewed existing domain UUID and isolated lab
UUID, empty network, disabled nested virtualization and matching CPU,
memory and disk configuration. It inspects the stopped domain, reuses the
definition validator, checks standalone disk capacity and format, rejects
managed save state and rechecks the exact inactive XML immediately before
starting. Before launch it compares both Rock Ridge and Joliet views of the
read-only NoCloud seed to the root-owned user-data and meta-data. The
archive must contain only the expected regular files and cidata volume.
ISO inspection uses a sealed bounded memory copy and an unprivileged
child, with the existing Pkgs Libvirt tooling (isoinfo and xorriso).
A mismatch stops before guest start. This verifies correspondence, not
independent approval of arbitrary cloud-init source. Use exclusive management of the lab. The boot state does not
start the guest without `libvirt_guest_boot_approved: true` and never starts
in check mode. It does not recreate the disk, change the network or
autostart policy, send serial input, log in, expose console contents or
execute a worker. On approval, it observes cloud-init NoCloud completion
and the expected hostname login prompt via the PTY console, then requests
ACPI shutdown and verifies the stopped state, unchanged inactive
definition and absence of active internal networks. Libvirt may retain its runtime
ownership on the read-only seed ISO. The boot helper holds the original
seed descriptor, checks its inode, single link, safe mode and content digest
after normal shutdown, and restores only that exact seed to root ownership.
It rechecks the strict stopped-fixture file set before reporting success.
A replaced, modified or unexpectedly writable seed, unsafe non-seed
ownership or abnormal shutdown fails closed. It never adopts an existing
foreign seed. Missing serial
evidence fails acceptance even when shutdown succeeds. A shutdown timeout
fails closed and may leave the isolated guest running; no forced stop is
issued. These observations are a bounded boot acceptance test, not proof
of complete guest isolation, successful login or safe worker execution.
Live boot acceptance is not established by the synthetic tests.


## Fixed offline worker probe

A fresh disconnected, define-only fixture may opt into the fixed probe with
`libvirt_guest_worker_probe_approved` set to `true` and a unique 64-character
lowercase hexadecimal `libvirt_guest_worker_probe_nonce` (both disabled
by default). Creation requires an empty lab; existing guests are not
adopted or retired. The root-owned cloud-init seed installs the bundled
read-only Python worker and a fixed root-only reporter. The reporter runs
the worker as the unprivileged nobody user without granting serial-device
access. The worker verifies the UID, GID, supplementary groups and loopback-only
interface inventory, then computes a fixed digest of the nonce. It takes
no caller-supplied program, file path, shell command or credentials.
The reporter checks successful exit and the exact result before emitting
the line to cloud-init output and the fixed guest serial device. It opens
only that terminal, without following links, and fails on a partial write.
It never runs caller-provided code or modifies the serial device's access
permissions.

For the separate approved boot, pass the same nonce and approval in
addition to the exact host and guest identities and ordinary boot
approval. The controller checks the prepared seed source, requires the
exact run-specific serial result, normal cloud-init completion and login
marker, and verifies graceful shutdown using the existing boot boundary.
The report distinguishes fixed probe verification from authorization of
general worker execution. Missing or stale evidence fails closed. A stopped-fixture timeout now
reports individual cloud-init, login and probe evidence flags, without
exposing raw console content.
Never use an old run identity, rerun a failed fixture automatically,
or treat this computation as proof of isolation against a malicious
guest. No agent, provider or real project task is provisioned by it.

## Network guard compatibility

For a freshly prepared named network, the guest role validates the companion
network role's same-run guard identity, using the legacy table by default
or the exact deterministic bridge-specific table. It rejects other table
names and verifies the live rules against the returned guard evidence.
The network role's bridge scope is opt-in and does not change the permitted
SSH-only policy or authorize untrusted workloads.


## Connected guest reboot policy

For an ordinary connected fixture, set `libvirt_guest_stop_on_reboot: true`
to request Libvirt's stop-on-reboot lifecycle action at creation. The
default retains automatic guest reboot behavior. This opt-in is not
available for the nested lab or the separate networkless definition path.
The Libvirt action named `destroy` stops the virtual machine; it does not
delete its disk. This variable does not alter existing guest definitions.
It is not a substitute for independently verified firewall lifetime,
disabled autostart, guarded start, or host restart containment.

## Connected lifecycle

Connected start, stop, and restart operate only on the existing enrolled guest.
They require the enclosing host lock, exact Libvirt host, domain and transient
network, and the original enrolled disk. Shutdown requires both the restricted
transport socket and service to be inactive and uses only bounded graceful ACPI
shutdown. This does not redefine the guest, regenerate SSH identity, recreate
disks, or force stop. The existing bounded disconnected boot is unchanged.
Validate the complete site transaction on a disposable fixture before recovery.

## The first boot's medium

State `present` starts a new guest with its cloud-init data in a CD drive (`virt-install --cloud-init`) and saves the
guest's definition with that drive empty. The running guest therefore keeps the medium until it is shut off once, and
the start check of the connected lifecycle (state `started`) refuses a running guest whose CD drive holds a medium:
"Unexpected guest media".

The entry point `first_boot_media` takes that medium off the running guest. It empties every CD drive that holds a
medium in the running guest and none in the saved definition (`virsh change-media --eject --live`); a medium the saved
definition also has is the guest's own and is never touched. Nothing happens when no drive holds such a medium or when
the guest is not running, so it can stand in a play that runs often. The guest is given by its name and its UUID, and
another guest of that name is refused.

Call it once the guest's first boot has finished (for an Ubuntu guest: after `cloud-init status --wait` has returned
inside it). A medium taken away earlier leaves the guest without its first-boot settings.

```yaml
- name: "Take the first boot's medium off the running guest"
  ansible.builtin.include_role:
    name: cookscodeinc.utils.libvirt_guest
    tasks_from: first_boot_media
  vars:
    libvirt_guest_name: "vm-example"
    libvirt_guest_expected_uuid: "11111111-2222-4333-8444-555555555555"
```

An emptied drive keeps an empty `<source index='N'/>` in libvirt's running definition (the drive's place in the storage
chain). The start check accepts exactly that, in a running guest only: one attribute, nothing inside. Any source that
names a medium is refused as before, and so is any source at all in a saved definition.

## Resize an existing guest

The entry point `resize` gives an existing guest the size in `libvirt_guest_vcpus` and `libvirt_guest_memory_mib`, and
the disk in `libvirt_guest_resize_disk_gib` ([below](#a-larger-disk)). It does nothing when the guest already has them,
so it can stand in a play that runs often. Otherwise it:

1. checks the guest's and the host's UUID, and that the host has the CPU threads and memory
   (`libvirt_guest_resize_reserve_mib` stays free). Everything that is in the way is named at once, before any change;
2. in the guest, waits until `libvirt_guest_resize_idle_command` prints nothing, then stops
   `libvirt_guest_resize_units`;
3. on the host, holds the libvirt lifecycle lock, asks the guest to shut down (never by force), changes only its vCPUs,
   memory and CPU topology, and starts it again. Disk, network, UUID and autostart stay;
4. waits for the guest and starts the services again (`libvirt_guest_resize_restart_units`).

If the guest does not shut down in `libvirt_guest_shutdown_timeout`, or does not start with the new size, the run stops
with the reason, the old size stays or is put back, and the services are started again. Guests with NUMA cells, pinned
or individually managed vCPUs are refused.

A run that holds the lifecycle lock itself (`cookscodeinc.utils.libvirt_network`, `lifecycle_lock_take`) hands on
`libvirt_network_lock_run`; the resize then works under that lock.

Run it on the guest to use step 2, with the libvirt host in `libvirt_guest_resize_host`:

```yaml
- hosts: "build_guests"
  tasks:
    - ansible.builtin.include_role:
        name: "cookscodeinc.utils.libvirt_guest"
        tasks_from: "resize"
      vars:
        libvirt_guest_name: "vm-build"
        libvirt_guest_expected_uuid: "11111111-2222-4333-8444-555555555555"
        libvirt_guest_vcpus: 8
        libvirt_guest_memory_mib: 16384
        libvirt_guest_resize_host: "kvm-host.example.invalid"
        libvirt_guest_resize_idle_command: ["docker", "ps", "--quiet"]
        libvirt_guest_resize_units: ["build-worker.service"]
```

### A larger disk

`libvirt_guest_resize_disk_gib` gives the guest's one disk (a qcow2 file) that size. It only grows: a smaller size is
refused. Nothing in the disk is moved or deleted.

- A guest that runs keeps running: the disk grows under it (`virsh blockresize`), then its last partition and the ext4
  file system on it, which must be the root file system (`growpart`, `resize2fs`). Each grows only when there is room
  behind it, so a run that was cut off is finished by the next one.
- The disk of a guest that is off grows in its file and the guest stays off. An Ubuntu cloud image takes the new room
  into use by itself when it starts; the next run on the started guest does it too.
- The disk's file holds only what the guest has written so far. The role counts it as filled to its new size, on the
  file system it is really on, and keeps `libvirt_guest_resize_disk_reserve_gib` free. A refusal names the free room and
  the largest size that fits. What other guests' files may still grow to is not counted.
- Refused as well: a guest with more than one disk, a disk that is not a qcow2 file, and a guest with snapshots or a
  saved state.

The last step runs inside the guest: on the guest itself, as above, or from the host that runs libvirt through a command
that leads into the guest. With `libvirt_guest_resize_cpu_memory: false` the guest is never shut down:

```yaml
- hosts: "kvm_host"
  tasks:
    - ansible.builtin.include_role:
        name: "cookscodeinc.utils.libvirt_guest"
        tasks_from: "resize"
      vars:
        libvirt_guest_name: "vm-build"
        libvirt_guest_expected_uuid: "11111111-2222-4333-8444-555555555555"
        libvirt_guest_resize_cpu_memory: false
        libvirt_guest_resize_disk_gib: 120
        libvirt_guest_resize_guest_command:
          ["ssh", "-o", "BatchMode=yes", "-i", "/etc/example/key", "admin@192.0.2.10", "sudo", "-n"]
```

## Remove a VM completely

`libvirt_guest_state: teardown` with a `libvirt_guest_network` removes the guest and frees its disk. It cannot be undone.
It works for ordinary and nested-virtualization guests, running or off, and needs `libvirt_guest_teardown_approved: true`
and the exact UUIDs of the guest, its network and the host (the one libvirt reports: `virsh capabilities`). It:

1. looks first and changes nothing. It stops when the guest, host or network has another UUID; when the guest's folder
   holds anything besides its disk, `user-data.yml` and `network-config.yml` (it lists the rest); when another guest uses
   a file of that folder; when there are snapshots, checkpoints or a saved state; when the guest keeps UEFI variables or
   a TPM (a Windows guest: not removed by this state);
2. asks the guest to shut down and waits at most `libvirt_guest_shutdown_timeout` seconds. It is never forced: if it does
   not shut down, nothing is removed;
3. deletes the disk the definition names and the two first-boot files, then the empty folder, then the storage pool
   virt-install made for that folder, and last the definition. The definition proves whose disk it is, so a run that was
   interrupted is finished by the next one;
4. looks again and fails when anything is left.

A second run finds nothing and changes nothing. The downloaded cloud image stays: guests share it. `--check` lists what
would go. Like the connected lifecycle, it runs only inside a root transaction that holds the host's libvirt lifecycle
lock (`/run/cookscodeinc-libvirt-lifecycle/host.lock`).

A role that makes a VM takes it away in the reverse order of creation, in one such transaction:

1. what lets others reach the guest: `cookscodeinc.utils.libvirt_ssh_transport` with
   `libvirt_ssh_transport_state: teardown`, if it has one (`teardown_probe` looks at it before anything is changed);
2. what lets the guest out: a relay, then `cookscodeinc.utils.egress_proxy` with `egress_proxy_state: absent` for this
   network. Both take their rules out of the network's guard; the network's teardown refuses while one is left;
3. the guest (this role);
4. the network with its guard (`cookscodeinc.utils.libvirt_network`, `libvirt_network_state: teardown`), which refuses
   while a guest is defined on it;
5. the VM role's own folders: keys, identities, state.

```yaml
- name: "Remove the guest and its disk"
  ansible.builtin.include_role:
    name: "cookscodeinc.utils.libvirt_guest"
  vars:
    libvirt_guest_state: "teardown"
    libvirt_guest_teardown_approved: true
    libvirt_guest_name: "vm-build"
    libvirt_guest_network: "vm-build"
    libvirt_guest_expected_uuid: "11111111-2222-4333-8444-555555555555"
    libvirt_guest_expected_host_uuid: "99999999-2222-4333-8444-555555555555"
    libvirt_guest_expected_network_uuid: "22222222-2222-4333-8444-555555555555"

- name: "Remove its network and guard"
  ansible.builtin.include_role:
    name: "cookscodeinc.utils.libvirt_network"
  vars:
    libvirt_network_state: "teardown"
    libvirt_network_teardown_approved: true
    libvirt_network_name: "vm-build"
    libvirt_network_bridge: "virbr-build"
    libvirt_network_subnet: "192.168.100.32/28"
    libvirt_network_guard_scope: "bridge"
    libvirt_network_expected_uuid: "22222222-2222-4333-8444-555555555555"
    libvirt_network_expected_host_uuid: "99999999-2222-4333-8444-555555555555"
```
