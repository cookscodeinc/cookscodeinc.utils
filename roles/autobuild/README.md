# Autobuild

Build software from a selected Git ref with Make, CMake, or Meson. Package management
uses the shared `cookscodeinc.utils.pkg_manager` role. Build commands run as the
selected non-root account; only package management and installation may elevate.

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| `autobuild_debug` | `bool` | Enable diagnostic output. | `false` |
| `autobuild_git_repo` | `dict` | Repository provider, owner, name, optional tags, ref, URL and token. | `repository map (empty name and owner)` |
| `autobuild_build` | `dict` | Build options including enable, script, flags, install, checkinstall, library and update_alternatives. | `clone-only; make; install true` |
| `autobuild_pkgs` | `dict` | Package lists keyed by target package manager. | `apt, dnf, pacman: empty lists` |
| `autobuild_bashrc` | `dict` | Optional Bash configuration: enabled, marker and block. | `legacy bashrc or {}` |
| `autobuild_build_user` | `str` | Non-root build account; defaults to the invoking or sudo account. | `sudo or invoking user` |
| `autobuild_source_root` | `path` | Source checkout root; defaults to the build account home plus .ansible-git-repos. | `<home>/.ansible-git-repos` |
| `autobuild_package_root` | `path` | Package output root; defaults to the build account home plus .ansible-packages. | `<home>/.ansible-packages` |
| `autobuild_install_root` | `path` | Installation root; defaults to /opt. | `/opt` |
| `autobuild_manage_packages` | `bool` | Manage required packages through the shared package manager. | `true` |
| `autobuild_install_become` | `bool` | Escalate privileges for installation. | `true` |
| `autobuild_git_update` | `bool` | Update an existing source checkout. | `true` |
| `autobuild_provider_urls` | `dict` | Git provider base URLs. | `GitHub, GitLab, freedesktop GitLab` |
| `autobuild_alternative_priority` | `int` | Priority when registering an executable alternative. | `50` |

## Example

```yaml
- name: Build a source package
  ansible.builtin.include_role:
    name: "cookscodeinc.utils.autobuild"
  vars:
    autobuild_git_repo:
      provider: "github"
      owner: "example"
      name: "example"
      tags: ["v1.2.3"]
    autobuild_build:
      enable: true
      script: "cmake"
      flags: "-DBUILD_TESTING=OFF"
      install: true
      checkinstall: false
    autobuild_pkgs:
      apt: ["cmake", "build-essential"]
```

The repository must provide a name and an owner (or an explicit URL).
Provide either `tags` or `ref`; when neither is set, the provider API supplies
a tag when available, otherwise HEAD is used. An explicit URL without a ref
uses HEAD without querying a provider. Set `enable: false` for clone-only use.
Both `enable` and legacy `enabled` are accepted; `cmake-build` and
`cmake-make` are aliases for `cmake`. The legacy
`pkg-source-build-init-routine.yml` entry point and `build_paths` remain
supported. Build checkouts are separated by ref to prevent build-directory
contamination; clone-only checkouts use the repository name.

By default builds are installed under the installation root in a versioned
prefix; set `install: false` to compile only, or `install_prefix` to override
the derived prefix for a single ref. Duplicate versioned prefixes are rejected. Make projects without configure scripts must support the
conventional PREFIX install variable. Checkinstall is supported on Debian-family
targets with numeric version tags; it packages the selected build tool's install
command. With Checkinstall, a ref whose package (`<package_name>-<version>`) is
already installed is skipped entirely, so repeat runs neither fetch nor rebuild it;
set `skip_if_installed: false` to force a rebuild. Without Checkinstall, build and
installation steps run again on subsequent executions. `env` sets the environment
for configure, compile and install (for example `PATH`, `PKG_CONFIG_PATH` or
`CMAKE_PREFIX_PATH` pointing at dependencies built into another prefix), and
`jobs` limits parallel compile jobs on hosts with little memory.
Set `recursive: false` in the repository settings to skip git submodules the build does not need.
Optional alternatives and library-cache updates require privilege.
Bash configuration is opt-in. The original unused action switches have been replaced by the build options.
No upstream builds are guaranteed to work without
their own project-specific dependencies and build options.
