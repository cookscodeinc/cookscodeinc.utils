# Ubuntu's key for its cloud images

`ubuntu-cloudimage-key.gpg` is the public key Ubuntu signs the lists of its cloud images with, and nothing else.

| | |
| :--- | :--- |
| Name | UEC Image Automatic Signing Key <cdimage@ubuntu.com> |
| Fingerprint | `D2EB 4462 6FDD C30B 513D 5BB7 1A5D 6C4C 7DB8 7C81` |
| Made | 15 September 2009, 4096 bits RSA, no end date |
| Taken from | `/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg` of Ubuntu's package `ubuntu-keyring` 2023.11.28.1, on 26 December 2026 |
| Compared with | <https://ubuntu.com/docs/public-images/public-images-how-to/verify-image-checksum/>, where Ubuntu names the fingerprint |

The file is here because only Ubuntu has a package with it everywhere. The package's file has a second key, of
Canonical's internal image builder; it is left out. If Ubuntu changes its key, the check of the signature fails and no
image is taken: this file then has to be replaced, with the new fingerprint here and in `tests/test_cloud_image.py`.
