---
layout: "default"
title: "Libvirt Network Design"
description: "Architecture, isolation and acceptance of the disposable agent network."
nav_order: 3
parent: "Tutorials"
---

# Network architecture and acceptance

![Isolated Libvirt agent fixture network]({{ '/assets/images/libvirt-network-design.svg' | relative_url }})

## Scope and role boundaries

This is a temporary, single-guest validation network, not a production
worker network. The package collection installs system dependencies;
the cloud image utility verifies the signed Ubuntu release and digest;
the network utility owns the dedicated bridge and scoped firewall;
the guest utility creates the reviewed VM. The Docker collection's
agent VM playbook coordinates those roles. Agent environment deployment
and registration are separate operations, gated on security acceptance.

The diagram uses an example private subnet. Select an unused /28 and
unique name, bridge and MAC through the role variables, not by reusing
the example unconditionally. For a separate fixture, the opt-in bridge
scope derives a distinct guard table from that bridge; the legacy table
and existing network remain unchanged. The drawing illustrates the legacy
scope. The role verifies the new table's exact policy before returning
same-run evidence to the guest role.

## Security policy

The network has no forwarding element, NAT, DHCP, DNS service or
autostart. The guest has one virtual interface with a static IPv4
address, no default route, DNS servers, IPv6 autoconfiguration or
link-local addresses. The controller uses a dedicated fixture SSH key
and a verified guest host key, not trust on first use.

The scoped nftables table is installed before the network is created.
Its input and output base chains permit only controller-originated
IPv4 TCP port 22 connections and their tracked replies on the fixture
bridge. The forward chain drops traffic entering or leaving that
bridge. Unrelated interfaces retain their existing policy; the role
does not replace or flush UFW or Libvirt firewall rules. Other host
policy may still deny an otherwise permitted connection.

The absent route is defense in depth, not proof of isolation. A guest
administrator can create routes. Verify actual filtering with a
controlled test destination, positive controls and packet observation.
The current guard is temporary; loss of its rules while a VM is running
is outside the accepted lifecycle.

## Provisioning and operational checks

1. Review the exact collection candidates, image provenance, available
   virtualization and host network collisions. Run role preflight with
   creation approval disabled before authorizing a new fixture.
2. Install the guard, create the transient network and verify live
   XML and rules before attaching the guest. Confirm only the expected
   VM, interface, storage and security label were added.
3. Retrieve the guest's public host key through a trusted console or
   separately approved read-only disk inspection. Keep private keys on
   the controller and use an isolated known-hosts file. Verify SSH,
   cloud-init status, static addressing, routes and DNS.
4. Confirm a real host TCP service is reachable from the controller
   and that the guest cannot connect to it. Use a disconnected canary
   namespace, an unused private subnet and temporary exact host routes
   for forwarding tests. Observe packets at both interfaces. Restore
   the original routes, remove the owned canary resources and compare
   the original guard. A timeout without positive controls is not proof.
5. Verify IPv6 separately. Never enable global IPv6 forwarding or
   weaken the production host firewall merely to make a test possible.
6. Review restart, reload and fail-closed startup behavior in a
   separately approved maintenance or disposable lab environment.
   Keep untrusted workloads and credentials off the fixture until all
   required acceptance checks pass.

## Acceptance evidence and limits

| Check | Status |
| --- | --- |
| Live KVM guest and enforcing AppArmor | Passed on validation host |
| Verified host key and controller SSH | Passed |
| Static IPv4; no external routes or DNS | Passed |
| Guest to reachable host SSH denied | Passed |
| Outbound IPv4 forwarding | Passed with canary packet capture |
| Inbound IPv4 forwarding | Passed with canary packet capture |
| Temporary canary cleanup and guard parity | Passed |
| Active IPv6 policy and live path | Pending |
| Reload, restart and fail-closed persistence | Pending |
| Clean boot with corrected cloud-init | Pending |
| Agent installation, registration and workload | Pending |

The IPv4 packet captures showed matching packets at the sending-side
host interface and none at the receiving-side interface. This
establishes observed denial on those paths, not exclusive attribution
to a particular firewall rule or a universal security guarantee.
On the validation host, IPv6 forwarding and bridge IPv6 were disabled;
that observation does not substitute for active IPv6 tests.

## Failure recovery and retirement

A failed creation intentionally retains the installed guard and rejects
collisions on ordinary retry. After verified retirement, an operator may
explicitly approve reuse of an unchanged guard for the same vacant
fixture network. The role checks all live and inactive guest references,
subnet and bridge collisions, and exact rules and chain order; it does
not modify the retained guard. It checks policy again before and after
creating the transient network. Exclusive operator control remains
required, and concurrent guard changes are not covered by this check. Inspect the partial state before attempting
recovery. Do not adopt or delete an existing resource based solely on
its name. Verify ownership, UUIDs and paths, then stop the exact guest
before removing the exact owned network and firewall table. The role's
state `teardown` does that removal, once no guest is defined on the
network. Preserve
unrelated guest disks, networks, rules and host packages. Never flush
global firewall state. Cleanup failures block further provisioning.

Package bootstrap requires offline staging or separately approved,
restricted access for trusted setup. Do not silently attach the VM to
an existing NAT network. This fixture is not an authorization to run
untrusted agents, transmit credentials or incur provider costs.
