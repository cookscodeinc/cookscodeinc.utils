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
on boot activation. The teardown state requires separate approval and
retires just the verified transport pair after graceful service stop.
Neither state has been exercised against the shared fixture. No key
material is copied, generated, or logged.

## Role Variables

| Variable | Type | Purpose | Default |
| :--- | :--- | :--- | :--- |
| `libvirt_ssh_transport_state` | str | Inspect or transition an existing restricted transport. | `"inspect"` |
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
