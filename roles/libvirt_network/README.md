# Libvirt Network

Prepare a temporary, single-guest test network on an Ubuntu host. Requires
Libvirt and the nft command (provided by the system package manager).
No persistent network, automatic startup, NAT, DHCP or DNS forwarding.
A dedicated firewall table permits controller-initiated IPv4 SSH and
its replies only; unrelated interfaces retain their existing policy.
No existing firewall table, UFW policy or network is replaced or flushed.

## Network Design

![Isolated Libvirt agent fixture network](docs/network-design.svg)

See the [network architecture and acceptance guide](docs/network-design.md)
for role boundaries, traffic policy, validation and failure recovery.

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `libvirt_network_debug` | bool | Display non-sensitive network plan details. | `false` |
| `libvirt_network_create_approved` | bool | Authorize temporary test network creation. | `false` |
| `libvirt_network_reuse_guard_approved` | bool | Reuse an exact existing guard on a vacant fixture network. | `false` |
| `libvirt_network_guard_scope` | str | Legacy table or separate bridge-specific table. | `"legacy"` |
| `libvirt_network_uuid` | str | UUID of a new network; empty lets libvirt pick one. | `""` |
| `libvirt_network_name` | str | Dedicated test network name. | `"agent-sandbox"` |
| `libvirt_network_bridge` | str | Dedicated bridge name. | `"virbr-agent"` |
| `libvirt_network_subnet` | str | Reviewed unused private IPv4 /28 subnet. | `""` |
| `libvirt_network_mac` | str | Dedicated guest network MAC address. | `"52:54:00:00:00:02"` |
| `libvirt_network_state` | str | `present`, `inspect`, `started`, `stopped`, `recover`, or `teardown`. | `"present"` |
| `libvirt_network_expected_uuid` | str | Exact original transient network UUID. | `""` |
| `libvirt_network_expected_host_uuid` | str | Exact Libvirt host UUID. | `""` |
| `libvirt_network_expected_guest_uuid` | str | Exact enrolled guest UUID. | `""` |
| `libvirt_network_recover_approved` | bool | Explicit approval for network recovery. | `false` |
| `libvirt_network_start_approved` | bool | Explicit approval for network start. | `false` |
| `libvirt_network_stop_approved` | bool | Explicit approval for network stop. | `false` |
| `libvirt_network_teardown_approved` | bool | Separate explicit approval for transient network teardown. | `false` |
| `libvirt_network_persistent` | bool | Treat the fixture as persistent: a defined, autostarted network whose guard is reloaded from `/etc` before libvirt at boot. | `false` |
| `libvirt_network_persist_approved` | bool | Explicit approval for `libvirt_network_state: persist`. | `false` |
| `libvirt_network_guest_autostart` | bool | During persist, whether the guest autostarts with libvirt: `true` sets it, `false` removes it. | `false` |
| `libvirt_network_guard_extra_comments` | list | Comments of reviewed tagged accept rules (for example a relay) excluded from the exact base-guard comparison. | `[]` |

Read-only preflight is the default. Creation requires explicit approval
and a currently unused private /28, name, bridge, and MAC address.
The network is transient; the guard is not persistent across reboot.
Never attach a second guest or start an untrusted worker. The network
and firewall must be tested on the actual host, including reload behavior.
No package egress is provided. Other host policies may block controller
SSH; do not weaken existing policy to make it work. A failed creation
intentionally retains any installed guard, and an ordinary rerun refuses collisions.
Explicit guard reuse is limited to a vacant network and bridge with no
guest or subnet collision. The complete existing rules and chain order
must match the expected policy before and after creating the network.
When invoking the existing agent VM playbook, pass the role variable
as a typed Boolean in the dedicated inventory, or as JSON extra vars
(`-e '{"libvirt_network_reuse_guard_approved":true}'`).
The reuse path does not write firewall rules. Use exclusive operator
control and retain retirement evidence; this is not an atomic lifecycle
or a guarantee against concurrent firewall changes.
Cleanup requires a separately reviewed operator action after the guest is
stopped. Do not flush firewall tables or remove an active guard.

## Separate fixture networks

The default legacy guard remains unchanged. To prepare a distinct fixture
without colliding with an existing guard, set
`libvirt_network_guard_scope: "bridge"` and supply a new, reviewed bridge,
network, MAC and unused subnet. The table name is derived deterministically
from the validated bridge name; the legacy table is never replaced or reused
by this profile. The same-run guard identity and exact rules are checked
before guest attachment by the companion guest role. Both roles must be
installed from compatible reviewed collection artifacts.

This option does not permit a second guest on the same bridge, enable
forwarding or add an inference/API port exception. The guards and networks
remain transient. Review lifecycle and isolation separately before running
untrusted workloads or allowing any additional traffic.

## Existing fixture lifecycle

![Guarded VM recovery sequence](docs/guarded-vm-recovery.svg)

Use the bridge-specific guard profile and exact enrolled identity values.
`inspect` reads both live and inactive definitions, validates the transient
network, checks bridge addresses and ports, and compares the complete guard
when present. A stopped fixture with a missing network or guard is reported
as needing repair, not as ready. A running guest with missing containment
fails inspection.

Recovery is intended to repair containment before creating the original
transient network from its recorded UUID. Stop and teardown leave any
reviewed firewall guard in place; neither state undefines a persistent
network or removes guest storage. Mutation requires an enclosing root-owned
host transaction holding the exclusive lifecycle lock; the role checks the
actual process ancestry before inspecting or changing the fixture. Use only
the reviewed site entrypoint once it has passed runtime acceptance. Check
mode performs only inspection and does not prove runtime acceptance.

## Surviving host reboots (`persist`)

A transient fixture loses its network and guard at every host reboot. Run the role once with
`libvirt_network_state: persist`, `libvirt_network_persistent: true` and
`libvirt_network_persist_approved: true` on a verified, present fixture. It saves the exact live
guard to `/etc/cookscodeinc-agent-guards/<table>.nft`, enables `cookscodeinc-agent-guards.service`
(loads every saved guard before libvirt), installs a libvirt network hook that refuses to start a
guarded network whose guard is not loaded and disables IPv6 on its bridge, defines the same
network persistently (same UUID) and autostarts it. The guest autostarts only with
`libvirt_network_guest_autostart: true`; with `false`, a guest that still has autostart from an earlier run loses
it, so the setting decides both ways. Later lifecycle runs pass
`libvirt_network_persistent: true`; a stopped persistent network is started, never recreated.
