# Restricted Libvirt SSH transport

Inspect and recover the existing enrolled fixed SSH listener on an isolated
Libvirt fixture. It verifies the original root-owned systemd units, rejects
effective overrides, preserves disabled socket boot policy, and authenticates
only through the existing pinned identity to TCP port 22. An acceptance
failure stops the original socket and service without touching the firewall,
guest enrollment, or disk. Live lifecycle work requires the host transaction
lock and exact approved site values.

The present state installs only missing exact unit files after explicit
configuration approval; it never enrolls a guest, starts a socket or turns
on boot activation. No key material is copied, generated, or logged.

## Remove the transport

`libvirt_ssh_transport_state: teardown` removes the two units and the private
socket, and nothing else: the guest, its firewall, the account and its keys
stay. It needs `libvirt_ssh_transport_lifecycle_approved: true` and
`libvirt_ssh_transport_teardown_approved: true`, and it runs only inside a root
transaction that holds the host's libvirt lifecycle lock
(`/run/cookscodeinc-libvirt-lifecycle/host.lock`). It signs in nowhere, so the
three `enrolled` settings are not needed.

1. It looks first and changes nothing. It stops when a unit file is not byte
   for byte the one these settings make (so a socket that leads to another
   guest is never removed), when systemd uses an override or starts the socket
   at boot, when something else is at the socket's path, or when a socket file
   is there without any unit.
2. It stops the socket and then the service. Open connections end.
3. A socket file that is still there after the stop was left by a host that
   lost its power. It is deleted as the account whose home it is in.
4. It deletes the unit files, reloads systemd, and looks again; it fails when
   anything is left.

An interrupted run is finished by the next one. A second run changes nothing.

`libvirt_ssh_transport_state: teardown_probe` is the first step alone, without
an approval and without the lock, for a role that must know everything before
its own first change. It leaves `libvirt_ssh_transport_teardown_found`:
`files` (the unit files and the socket that are there), `units` (`socket`,
`service`) and `loaded` (units without a file that systemd has not forgotten
yet). With `--check` the state `teardown` does the same.

## Role Variables

| Variable | Type | Purpose | Default |
| :--- | :--- | :--- | :--- |
| `libvirt_ssh_transport_state` | str | Inspect or transition an existing restricted transport: `present`, `inspect`, `started`, `stopped`, `recover`, `teardown_probe` or `teardown`. | `"inspect"` |
| `libvirt_ssh_transport_name` | str | Existing unit basename without its suffix. | `""` |
| `libvirt_ssh_transport_socket_path` | str | Existing private socket path. | `""` |
| `libvirt_ssh_transport_controller_user` | str | Existing enrolled controller account. | `""` |
| `libvirt_ssh_transport_controller_uid` | int | Exact controller numeric UID. | `-1` |
| `libvirt_ssh_transport_controller_gid` | int | Exact controller numeric GID. | `-1` |
| `libvirt_ssh_transport_guest_address` | str | Exact guest IPv4 address with fixed TCP destination port 22. | `""` |
| `libvirt_ssh_transport_expected_host_uuid` | str | Recorded Libvirt host UUID. | `""` |
| `libvirt_ssh_transport_expected_guest_uuid` | str | Recorded Libvirt guest UUID. | `""` |
| `libvirt_ssh_transport_expected_network_uuid` | str | Recorded transient Libvirt network UUID. | `""` |
| `libvirt_ssh_transport_socket_sha256` | str | SHA256 of the reviewed installed socket unit. | `""` |
| `libvirt_ssh_transport_service_sha256` | str | SHA256 of the reviewed installed service unit. | `""` |
| `libvirt_ssh_transport_enrolled_identity_file` | str | Path to the existing agent SSH identity; never read into Ansible. | `""` |
| `libvirt_ssh_transport_enrolled_known_hosts` | str | Existing pinned SSH known hosts file. | `""` |
| `libvirt_ssh_transport_enrolled_guest_user` | str | Existing restricted guest account. | `""` |
| `libvirt_ssh_transport_lifecycle_approved` | bool | Explicit approval of an existing transport lifecycle transition. | `false` |
| libvirt_ssh_transport_configuration_approved | bool | Explicit approval to install only missing reviewed units. | false |
| libvirt_ssh_transport_teardown_approved | bool | Separate approval to remove only the reviewed unit pair. | false |
