# Utilities

## Package Facts

Gater facts from all hosts and tests if important packages have been installed.

``` shell
$ ansible-playbook cookscodeinc.utils.general
```

## Ansible Examples

**Example A:** Run a single specific task cleanly

``` shell
- name: Collect package details across nodes
  ansible.builtin.include_role:
    name: cookscodeinc.utils.general
  vars:
    general_task_action: "package_facts"
```

**Example B:** Chain multiple tasks together using the flags

``` shell
- name: Clean up apt and reload configuration
  ansible.builtin.include_role:
    name: cookscodeinc.utils.general
  vars:
    general_enable_apt_clean: true
    general_enable_reload_shell: true
```

## Rolling updates and the full host name

```yaml
- hosts: linux
  become: true
  serial: 1
  tasks:
    - ansible.builtin.include_role:
        name: cookscodeinc.utils.general
        tasks_from: rolling_updates   # or fqdn_fix
      vars:
        general_rolling_updates_service: nginx
```

| Variable | Default | What it is |
| --- | --- | --- |
| `general_rolling_updates_service` | `""` | Entry point rolling_updates: a service that must run before patching and again after it (empty: no check). |
| `general_rolling_updates_hold_packages` | `[]` | Packages DNF leaves as they are. |
| `general_fqdn_domain` | `""` | Entry point fqdn_fix: the domain of the machine's full name. |
