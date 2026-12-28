# Egress proxy

A locked-down way out of a guarded guest network: Squid (the distribution package, installed through
`cookscodeinc.utils.pkg_manager`) listens only on the host's address on each network's bridge, and lets that
network's guests reach only the domains listed for it. Everything else is refused. Downloads are cached, so a
Windows update is fetched once. First user: the Windows agent VM (`cookscodeinc.utils.libvirt_guest`,
`libvirt_guest_windows_proxy`), for Windows Update and Defender.

## Role Variables

| Variable | Type | Description | Default |
| :--- | :--- | :--- | :--- |
| `egress_proxy_state` | str | `present`, `absent` (package removed) or `teardown` (cache and configuration deleted too). | `"present"` |
| `egress_proxy_debug` | bool | Display the state and network names. | `false` |
| `egress_proxy_networks` | list | One entry per guarded guest network (below). | `[]` |
| `egress_proxy_allowed_private_addresses` | list | Private address ranges that an allowed domain may lead to all the same (below). | `[]` |
| `egress_proxy_max_connections` | int | Connections one guest may have open at the same time; more are refused. | `64` |
| `egress_proxy_idle_timeout` | int | Seconds without data after which a connection is closed. | `300` |
| `egress_proxy_cache_size_mb` | int | Disk cache for downloads, in MB. | `20480` |

Each network: `name` (a-z, 0-9, `_`), `listen_address` (the host's address on the bridge; never `0.0.0.0` or
`127.0.0.1`), `port` (default 3128, above 1024), `clients` (address/prefix) and `allowed_domains` (a leading dot
matches the domain and every subdomain); `plain_http: true` when the guest needs http on port 80 too, as apt and Windows
Update do; for a guarded network also `bridge` and `guard_table` (below).

```yaml
egress_proxy_networks:
  - name: agent_windows
    listen_address: 192.168.100.113
    port: 3128
    clients: ["192.168.100.114/32"]
    allowed_domains:
      - .windowsupdate.com
      - .update.microsoft.com
      - .delivery.mp.microsoft.com
      - .download.microsoft.com
      - .wdcp.microsoft.com
      - .wd.microsoft.com
    plain_http: true
```

## Several callers

Each play or role that calls this role lists only its own networks. The role keeps every network it is given as a
small root-only file on the host (`/etc/cookscodeinc-egress-proxy/networks.d/<name>.json`) and writes Squid's
configuration and the boot guards service from all of them, so a run for one guest never removes another guest's
network. `egress_proxy_state: absent` (or `teardown`) takes only the listed networks out; the package, the service
and the cache go only when no network is left. On the first run after an upgrade from a version without this
record, the networks already in the role-written configuration are carried over.

A network on record from a version without `plain_http` keeps http on port 80 until its own caller runs again.

## What the configuration allows

- `CONNECT` to port 443, and http on port 80 only for a network with `plain_http: true`. The cache manager is refused.
- An allowed name that leads to a private, loopback or link-local address is refused, so nobody who controls a name can
  open this host, another guest or the local network with it. A mirror of your own on such an address goes into
  `egress_proxy_allowed_private_addresses`. Squid looks the name up for this check and again, from its cache, for the
  connection.
- Per network: its listener (`myportname`), its clients and its domains, all three together. A guest on one network
  cannot use another network's listener or domains.
- `via off` and `forwarded_for delete`: the guest's address is not passed on.
- The whole file is written by the role and checked with `squid -k parse` before it replaces the old one.

## Guarded networks

A guarded guest network (`cookscodeinc.utils.libvirt_network`) lets nothing through but SSH from the host. Give the
network entry its `bridge` and `guard_table`, and exactly one `/32` client (the guest), and the role adds two
tagged rules to that guard, nothing else: guest -> `listen_address:port` (new and established) and the replies.
The tags are `egress-proxy-<name>-request` and `egress-proxy-<name>-reply`; list both in the network's
`libvirt_network_guard_extra_comments` so its guard checks accept them. The service
`cookscodeinc-egress-proxy-guards` re-adds them at boot, after `cookscodeinc-agent-guards` has loaded the saved
guards. `absent` and `teardown` take the two rules out again.

```yaml
egress_proxy_networks:
  - name: agent_windows
    listen_address: 192.168.100.113
    clients: ["192.168.100.114/32"]
    allowed_domains: [.windowsupdate.com, .update.microsoft.com]
    bridge: virbr-windows
    guard_table: cookscodeinc_agent_guard_virbr_windows
```

## After a host reboot

Squid skips a listener whose address does not exist yet and does not try again, so it can miss a guest network's bridge
that comes up after it. `cookscodeinc-egress-proxy-listeners` waits at boot until the bridges have their addresses
(two minutes at most) and then restarts Squid. A run of the role does the same check for its own networks.

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.
