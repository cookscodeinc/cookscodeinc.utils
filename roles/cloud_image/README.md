# Cloud Image

Prepare a dated Ubuntu 22.04 or 24.04 amd64 cloud image from Canonical. Run
`cookscodeinc.pkgs.libvirt` first for host package prerequisites. This
utility verifies a detached signed SHA256SUMS with the installed Ubuntu
cloud image keyring, requires the independently reviewed digest, verifies
the downloaded image, and refuses to overwrite conflicting images.

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `cloud_image_state` | str | Prepare or verify a source image; present only. | `"present"` |
| `cloud_image_debug` | bool | Display verified image path and digest. | `false` |
| `cloud_image_release` | str | Dated release identifier (YYYYMMDD). | `""` |
| `cloud_image_sha256` | str | Reviewed expected SHA-256. | `""` |
| `cloud_image_ubuntu_version` | str | Ubuntu LTS: 22.04 or 24.04. | `"24.04"` |

A root-owned source image is retained in
`/var/lib/libvirt/images/ubuntu-<series>-<release>/`. On success the role
sets `cloud_image_verified_path` and `cloud_image_verified_sha256` for
the caller. Check mode validates local inputs but does not download or
verify the remote signature. Existing images are rechecked against the
signed manifest. No VM, network or firewall is configured. No image
removal is automated, since other guests may rely on it. A signature
validates provenance, not the absence of vulnerabilities; choose a
maintained release and update the guest before running workloads.
