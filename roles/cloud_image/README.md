# Cloud Image

Prepare a dated Ubuntu 22.04 or 24.04 amd64 cloud image from Canonical. Run
`cookscodeinc.pkgs.libvirt` first for host package prerequisites. This
utility verifies a detached signed SHA256SUMS with Ubuntu's signing key,
which it brings along ([where it is from](files/ubuntu-cloudimage-key.md)), requires the independently reviewed digest, verifies
the downloaded image, and refuses to overwrite conflicting images.

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `cloud_image_state` | str | Prepare or verify a source image; present only. | `"present"` |
| `cloud_image_debug` | bool | Display verified image path and digest. | `false` |
| `cloud_image_release` | str | Dated release identifier (YYYYMMDD), or `newest`: Ubuntu's newest image, its digest read from the signed list (`cloud_image_sha256` stays empty). | `""` |
| `cloud_image_source` | str | Where the images and signed lists come from: Ubuntu, a mirror, or `file:///` and a folder on the host with the same folders in it. The signature is checked in every case. | `"https://cloud-images.ubuntu.com/releases"` |
| `cloud_image_proxy` | str | Web proxy to fetch them through, such as `http://proxy.example.com:3128`. | `""` |
| `cloud_image_sha256` | str | Reviewed expected SHA-256. | `""` |
| `cloud_image_ubuntu_version` | str | Ubuntu LTS: 22.04 or 24.04. | `"24.04"` |
| `cloud_image_export_offline` | bool | Export the signed Jammy image and baseline locally. | `false` |
| `cloud_image_offline_workspace` | str | Existing private controller export directory. | `""` |

A root-owned source image is retained in
`/var/lib/libvirt/images/ubuntu-<series>-<release>/`. On success the role
sets `cloud_image_verified_path` and `cloud_image_verified_sha256` for
the caller. Check mode validates local inputs but does not download or
verify the remote signature. Existing images are rechecked against the
signed manifest. No VM, network or firewall is configured. No image
removal is automated, since other guests may rely on it. A signature
validates provenance, not the absence of vulnerabilities; choose a
maintained release and update the guest before running workloads.


## Optional offline package baseline export

Set `cloud_image_export_offline` to true and
`cloud_image_offline_workspace` to an existing private mode 0700
directory owned by the normal controller user. Use a trusted connected
Ubuntu controller with local Ansible connection, authorized privilege
escalation and `libguestfs-tools` installed through the package role.
The export is supported for verified Ubuntu 22.04 amd64 images. The
role uses read-only guestfish inspection of the signed and pinned source,
never mounts the image on the host, and refuses backing storage.
It publishes exact image bytes and the package status to the private
workspace without replacement, verifying image and baseline digests.
It exposes `cloud_image_offline_export` with image, image_sha256,
baseline and baseline_sha256 values for the offline Libvirt installer.
No worker or source image is booted. Existing matching exports are
unchanged; conflicting exports fail. Live guestfish execution requires
separate runtime acceptance.
