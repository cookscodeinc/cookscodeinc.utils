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
| `egress_proxy_cache_size_mb` | int | Disk cache for downloads, in MB. | `20480` |

Each network: `name` (a-z, 0-9, `_`), `listen_address` (the host's address on the bridge; never `0.0.0.0` or
`127.0.0.1`), `port` (default 3128, above 1024), `clients` (address/prefix) and `allowed_domains` (a leading dot
matches the domain and every subdomain).

```yaml
egress_proxy_networks:
  - name: agent_windows
    listen_address: 192.0.2.113
    port: 3128
    clients: ["192.0.2.114/32"]
    allowed_domains:
      - .windowsupdate.com
      - .update.microsoft.com
      - .delivery.mp.microsoft.com
      - .download.microsoft.com
      - .wdcp.microsoft.com
      - .wd.microsoft.com
```

## What the configuration allows

- Only ports 80 and 443; `CONNECT` only to 443. The cache manager is refused.
- Per network: its listener (`myportname`), its clients and its domains, all three together. A guest on one network
  cannot use another network's listener or domains.
- `via off` and `forwarded_for delete`: the guest's address is not passed on.
- The whole file is written by the role and checked with `squid -k parse` before it replaces the old one.

The guest network's firewall guard (`cookscodeinc.utils.libvirt_network`) still decides whether the guest may reach
the proxy's address and port at all.

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.
