# ISO Downloader

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `iso_downloader_state` | str | Role lifecycle state.; choices: present, absent, teardown | `"present"` |
| `iso_downloader_debug` | bool | Display non-sensitive role settings. | `false` |
| `iso_downloader_url` | str | HTTPS ISO URL; required for download. | `""` |
| `iso_downloader_sha256` | str | Trusted SHA-256 digest (64 hexadecimal characters). | `""` |
| `iso_downloader_directory` | path | Destination directory on the managed host. | `"/var/cache/iso_downloader"` |
| `iso_downloader_filename` | str | ISO filename, without directory components. | `""` |

Downloads one explicitly selected ISO with mandatory SHA-256 verification. No distribution URL or checksum is guessed. Removal requires the same digest and leaves the containing directory intact.

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.
