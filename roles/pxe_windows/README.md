# PXE Windows

Serves an unattended Windows 11 network install from an existing iPXE boot server. It writes four files into the
folder nginx serves as the boot URL:

| File | What it does |
| :--- | :--- |
| `menu.ipxe` | The iPXE menu. **Doing nothing boots the local disk** after `pxe_windows_menu_timeout` seconds. The Windows install erases a disk, so it is only ever picked by hand. |
| `winpeshl.ini` | Makes WinPE run `start.cmd` instead of its own shell. |
| `start.cmd` | Starts the network, maps the install share as `I:` (and the driver share as `Z:` if set), loads the drivers, then runs `setup.exe /unattend:`. |
| `autounattend.xml` | Answer file: erases disk `pxe_windows_disk_id` (UEFI/GPT layout), installs `pxe_windows_image_name` from `I:\<pxe_windows_install_wim>`, creates one local administrator and skips the out-of-box screens. |

iPXE loads `wimboot`, then injects `winpeshl.ini`, `start.cmd` and `autounattend.xml` into `X:\Windows\System32` of
the Windows boot image.

## Supported systems

The managed host is the boot server (Debian, EL 8/9); the role only writes files. Client machines must boot UEFI
iPXE (the `autoexec.ipxe` → `menu.ipxe` chain). The answer file uses a UEFI/GPT disk layout.

## Requirements

The role does not create these; they must already be in place on the boot server:

- nginx serving `pxe_windows_web_root` at `pxe_windows_boot_url`.
- The extracted Windows ISO and `wimboot` at `<pxe_windows_web_root>/<pxe_windows_image_path>`
  (`boot/bcd`, `boot/boot.sdi`, `sources/boot.wim`, `wimboot`).
- An SMB share (`pxe_windows_install_share`) holding the same extracted ISO, so setup can read `install.wim`
  (WinPE cannot read it over HTTP, and `boot.wim` does not contain it).
- Optionally an SMB share of `.inf` drivers (`pxe_windows_drivers_share`), for storage controllers WinPE cannot see
  and devices the installed system needs.
- `pxe_windows_admin_password` and, for a share user, `pxe_windows_share_password` in Vault.
- Ansible 2.18 or later.

## Security

WinPE must read `start.cmd` and `autounattend.xml` without signing in, so **anyone on the LAN who can reach the boot
URL can read the share password and the administrator password**. On the server they are readable only by root and the web server's group
(`www-data` on Debian, `nginx` on EL, `http` on Arch, set in `vars/<os_family>.yml`). Use a share account that can only read the install and driver shares (or guest access with
an empty `pxe_windows_share_user`), and change the administrator password after install.

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `pxe_windows_state` | str | Role lifecycle state.; choices: present, absent, teardown | `"present"` |
| `pxe_windows_debug` | bool | Display non-sensitive role settings. | `false` |
| `pxe_windows_web_root` | path | Directory nginx serves as the boot URL. | `"/var/www/html/pxe"` |
| `pxe_windows_boot_url` | str | HTTP URL that serves `pxe_windows_web_root`, e.g. `http://pxe.example.test/pxe`. Required. | `""` |
| `pxe_windows_image_path` | str | Folder under the boot URL holding the extracted Windows ISO and wimboot. | `"windows"` |
| `pxe_windows_menu_manage` | bool | Write `menu.ipxe`. Set false once a general PXE menu role owns it. | `true` |
| `pxe_windows_menu_timeout` | int | Seconds the menu waits before booting the local disk. | `10` |
| `pxe_windows_install_share` | str | SMB share holding the extracted Windows ISO, e.g. `\\pxe.example.test\install`. Required. | `""` |
| `pxe_windows_install_wim` | str | Path of install.wim inside the install share. | `"sources\install.wim"` |
| `pxe_windows_drivers_share` | str | Optional SMB share of `.inf` drivers. Empty skips drivers. | `""` |
| `pxe_windows_share_user` | str | User for both shares. Empty uses guest access. | `""` |
| `pxe_windows_share_password` | str | Password for the share user (Vault). Never logged. | `""` |
| `pxe_windows_image_name` | str | Image name inside install.wim to install. | `"Windows 11 Pro"` |
| `pxe_windows_product_key` | str | Install key. Default: Microsoft's generic Windows 11 Pro key (selects the edition, does not activate). Empty leaves it out. | `"VK7JG-NPHTM-C97JM-9MPGT-3V66T"` |
| `pxe_windows_disk_id` | int | Disk number setup erases and installs to. | `0` |
| `pxe_windows_admin_user` | str | Local administrator account created by setup. | `"admin"` |
| `pxe_windows_admin_password` | str | Password for the administrator (Vault). Required. Never logged. | `""` |
| `pxe_windows_locale` | str | Language, input and region locale. | `"en-US"` |
| `pxe_windows_timezone` | str | Windows time zone name. | `"UTC"` |

## States

- `present`: writes the four files (`menu.ipxe` only when `pxe_windows_menu_manage` is true).
- `absent`: removes those files. The Windows image tree, `wimboot` and the shares are left alone.
- `teardown`: the same as `absent`; this role creates nothing else.

## Example

```yaml
- name: Windows network install
  ansible.builtin.include_role:
    name: cookscodeinc.utils.pxe_windows
  vars:
    pxe_windows_boot_url: "http://pxe.example.test/pxe"
    pxe_windows_install_share: '\\pxe.example.test\install'
    pxe_windows_drivers_share: '\\pxe.example.test\drivers'
    pxe_windows_share_user: "pxe-reader"
    pxe_windows_share_password: "{{ vault_pxe_windows_share_password }}"
    pxe_windows_admin_password: "{{ vault_pxe_windows_admin_password }}"
```

## Future work

A lab mode where machines boot the network first, and Ansible picks one machine's boot entry by MAC address and then
restarts it. The menu keeps each entry behind its own label (`:local`, `:windows11`) so a per-machine script can jump
straight to one; the default for every machine stays the local disk.

## Testing

- `pytest tests/test_pxe_windows.py` renders every template and checks the menu default, the answer file XML,
  escaping of passwords and the CRLF line endings WinPE needs.
- `molecule test -s default` in this role checks the role contract.
- A real install needs a spare UEFI machine on the LAN: pick the install in the menu, and the disk is erased.

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.
