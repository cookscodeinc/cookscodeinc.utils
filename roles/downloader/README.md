# Downloader

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `downloader_state` | str | Role lifecycle state.; choices: present, absent, teardown | `"present"` |
| `downloader_debug` | bool | Display non-sensitive role settings. | `false` |
| `downloader_url` | str | HTTPS URL of the file (plain HTTP only on this host's loopback, 127.0.0.1 or localhost); required for download. | `""` |
| `downloader_sha256` | str | Trusted SHA-256 digest (64 hexadecimal characters). | `""` |
| `downloader_directory` | path | Destination directory on the managed host. | `"/var/cache/downloader"` |
| `downloader_filename` | str | Filename ending in `.iso` or `.msi`, without directory components. | `""` |
| `downloader_url_username` | str | Optional login name for a private mirror; set with `downloader_url_password_file`. | `""` |
| `downloader_url_password_file` | str | Absolute path, on the managed host, of a root-only file with that login's password (never logged). | `""` |

Downloads one explicitly selected file (an `.iso` image or an `.msi` installer) with mandatory SHA-256 verification. No distribution URL or checksum is guessed. Removal requires the same digest and leaves the containing directory intact.

Example: the official Win32-OpenSSH installer for a Windows guest (`cookscodeinc.utils.libvirt_guest`):

```yaml
downloader_url: "https://github.com/PowerShell/Win32-OpenSSH/releases/download/10.4.0.0p1-Preview/OpenSSH-Win64-v10.4.0.0.msi"
downloader_sha256: "788d8643464a01eb63640a2fd746f9ed23d106b5a901a35f88dc8cd40e446ac9"
downloader_directory: "/var/lib/libvirt/images/example-vm-media"
downloader_filename: "OpenSSH-Win64-v10.4.0.0.msi"
```

Example: a file from a private mirror on the same host, such as Forgejo's generic package registry kept by
`cookscodeinc.docker.forgejo` (`tasks_from: file_mirror`), signed in as its read-only account:

```yaml
downloader_url: "http://127.0.0.1:3300/api/packages/example/generic/virtio-win/0.1.302/virtio-win.iso"
downloader_sha256: "<the pinned SHA-256>"
downloader_directory: "/var/lib/libvirt/images/vm-media"
downloader_filename: "virtio-win.iso"
downloader_url_username: "forgejo-mirror"
downloader_url_password_file: "/etc/cookscodeinc-forgejo-mirror/password"
```

(Moved from `iso_downloader` on 2026-12-14; it now takes `.msi` files too.)

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.
