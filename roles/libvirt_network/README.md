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
| `libvirt_network_name` | str | Dedicated test network name. | `"vm-sandbox"` |
| `libvirt_network_name_prefix` | str | What a network's name must begin with; may be empty. | `"vm-"` |
| `libvirt_network_guard_label` | str | A word for the guard tables, unit and folder on the host; the role stops when the host has saved guards under another. | `""` |
| `libvirt_network_bridge` | str | Dedicated bridge name. | `"virbr-vm"` |
| `libvirt_network_subnet` | str | Reviewed unused private IPv4 /28 subnet. | `""` |
| `libvirt_network_mac` | str | Dedicated guest network MAC address. | `"52:54:00:00:00:02"` |
| `libvirt_network_state` | str | `present`, `inspect`, `started`, `stopped`, `recover`, `persist`, or `teardown`. | `"present"` |
| `libvirt_network_expected_uuid` | str | Exact original transient network UUID. | `""` |
| `libvirt_network_expected_host_uuid` | str | Exact Libvirt host UUID. | `""` |
| `libvirt_network_expected_guest_uuid` | str | Exact enrolled guest UUID. | `""` |
| `libvirt_network_recover_approved` | bool | Explicit approval for network recovery. | `false` |
| `libvirt_network_start_approved` | bool | Explicit approval for network start. | `false` |
| `libvirt_network_stop_approved` | bool | Explicit approval for network stop. | `false` |
| `libvirt_network_teardown_approved` | bool | Separate explicit approval to remove the network, its guard and what `persist` saved. | `false` |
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
Cleanup is the separately approved [complete teardown](#complete-teardown),
after the guest is removed. Do not flush firewall tables or remove an active guard.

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
transient network from its recorded UUID. Stop leaves any reviewed
firewall guard in place, undefines no persistent network and removes no
guest storage. Mutation requires an enclosing root-owned
host transaction holding the exclusive lifecycle lock; the role checks the
actual process ancestry before inspecting or changing the fixture. Use only
the reviewed site entrypoint once it has passed runtime acceptance. Check
mode performs only inspection and does not prove runtime acceptance.

## Check the lifecycle lock from another role

A role that removes or changes something before it calls this one (a relay, a proxy) can ask first whether the run may
change libvirt at all:

```yaml
- name: "Require the host's libvirt lifecycle lock"
  ansible.builtin.include_role:
    name: "cookscodeinc.utils.libvirt_network"
    tasks_from: "lifecycle_lock"
```

It stops with `Lifecycle lock refused: ...` unless root holds `/run/cookscodeinc-libvirt-lifecycle/host.lock` exclusively
in a process this run descends from, or by the run itself (below). It takes no settings, takes no lock and changes nothing. In check mode, which needs
no lock, it does nothing.

## Take the lifecycle lock for a run

A play that reaches the host by SSH is a new process for every task, so it cannot hold the lock itself. A small program on
the host holds it for the run, and gives it up when the run is over or dead:

```yaml
- block:
    - ansible.builtin.include_role:
        name: "cookscodeinc.utils.libvirt_network"
        tasks_from: "lifecycle_lock_take"
    # Work here. Hand libvirt_network_lock_run to the roles that check the lock.
    # This role's own states read it by themselves.
  always:
    - ansible.builtin.include_role:
        name: "cookscodeinc.utils.libvirt_network"
        tasks_from: "lifecycle_lock_release"
```

It is the same lock that the recovery and the launchers take, so only one of them works at a time. `lifecycle_lock_take`
waits up to `libvirt_network_lock_wait` seconds (240) for another one. The run is alive while Ansible runs on the host
itself (its own process counts, not the shell it was typed in), or while one of its commands runs in the SSH session it came
in by and the connection is there; after `libvirt_network_lock_idle` seconds (180)
without either, or a check, the lock is given up. The dead run never gets it back: its next check stops. So a play must
not work longer than that somewhere else between two steps on the host. It needs systemd, and an SSH session or a local
connection. To free the lock by hand: `systemctl stop 'cookscodeinc-libvirt-run-lock-*'`.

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

## Complete teardown

`libvirt_network_state: teardown` with `libvirt_network_teardown_approved: true` removes a network, saved or transient, so
that nothing of it is left: the network and its definition, its live guard table, and in `/etc/cookscodeinc-agent-guards`
its saved guard, its saved definition and its entry in `networks.json`. The other networks' entries stay as they are.

It needs the exact `libvirt_network_expected_uuid` and `libvirt_network_expected_host_uuid`, the bridge, the subnet and
`libvirt_network_guard_scope: "bridge"`, and the same host transaction as every other change of this role. It refuses,
with nothing removed, while

- a guest is still defined on the network, running or off (it names them);
- a proxy or relay still has its tagged rules in the guard (it names them): the boot services of those would fail at the
  next boot, so they are taken away first, also when `libvirt_network_guard_extra_comments` lists them;
- the guard holds any other rule than this role's own;
- the name, UUID, bridge, guard or saved files belong to another network.

A second run finds nothing and changes nothing. The guard goes after the network, so nothing runs on the bridge without
it. The guard loader service, the libvirt hook and the folder stay: every network of the host shares them. After the
last network `networks.json` is `{}`, and the loader and the hook have nothing to do.
The order of all calls that remove a VM is in the README of `cookscodeinc.utils.libvirt_guest`, "Remove a VM completely".
