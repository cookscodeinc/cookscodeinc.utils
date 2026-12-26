# Container Engine

Ansible utility role used to manage decoupled container composition environments and runtime engines.

## Overview

This role abstracts container composition mechanics away from application roles. It provides an isolated framework to synchronize target infrastructure lifecycle states natively across Docker Compose v2 or Podman Compose stacks.

## Role Variables

| Variable | Type | Description / Choices | Default |
| :--- | :--- | :--- | :--- |
| **container_engine_project_src** | str | The absolute host filesystem directory path containing the targeted composition infrastructure deployment file setup configuration layer. | `"/opt/container-stack"` |
| **container_engine_platform_type** | str | The targeted underlying context engine preference tool metric selecting active processing daemon runtime environment layers downstream. <br> Choices: `docker`, `podman` | `"docker"` |
| **container_engine_desired_state** | str | Deployment lifecycles baseline profile enforcement parameter managing creation hooks, container stack removal, or complete data purge actions. <br> Choices: `present`, `absent`, `teardown` | `"present"` |
| **container_engine_trigger_condition** | bool | Metric gate tracking validation conditional criteria evaluated explicitly before triggering engine execution modifications on systems. | `true` |
| `container_engine_podman_compose_executable` | path | Absolute path to the installed Podman Compose provider. | `/usr/bin/podman-compose` |
| **container_engine_pull_images** | bool | Control tracking boolean flag forcing layer registry synchronization lookup sweeps to pull images down to local nodes during initialization cycles. | `true` |
| `container_engine_remove_orphans` | bool | Docker only: also remove the project's containers whose service is no longer in the Compose file (below). | `false` |
| `container_engine_config_paths` | list | Docker only: files inside a mounted folder that the containers read when they start (below). | `[]` |

## Requirements

Docker uses the `community.docker` collection. Podman uses the installed
`podman-compose` executable on the target host; no Podman Ansible collection
is required by this role. Install the Compose provider using the target OS
package manager before selecting Podman. The explicit executable prevents
Podman from silently selecting another Compose provider.

For Podman, `present` runs an explicit pull only when requested, then starts
the stack in detached mode. Without the explicit pull, the provider may
still fetch missing images according to the Compose file and its policies.
`absent` and `teardown` both stop the project without requesting image or
volume removal. Missing Compose files make removal a no-op. Check mode
never invokes mutating Compose commands. Commands are reported as changed
when executed; Podman runtime idempotence is not inferred from text output.

## Dry runs (`--check`)

Before the first installation a dry run has written no Compose file. With `present` the role then reports `changed`, says
that a real run starts the stack here, and goes on; only the missing file is let pass, and a real run without it fails.
A dry run cannot tell a file that is not written yet from one that the calling role never writes. With the file there,
Docker Compose is asked in a dry run too; Podman is not.

## Usage Examples

### Example 1: Deploying a Stack via Docker Compose

```yaml
- name: Bring up application services
  ansible.builtin.import_role:
    name: cookscodeinc.utils.container_engine
  vars:
    container_engine_project_src: "/opt/my-app"
    container_engine_platform_type: "docker"
    container_engine_desired_state: "present"
    container_engine_trigger_condition: true
```

### Example 2: Tearing Down a Stack via Podman Compose

```yaml
- name: Purge application stack containers
  ansible.builtin.import_role:
    name: cookscodeinc.utils.container_engine
  vars:
    container_engine_project_src: "/opt/my-app"
    container_engine_platform_type: "podman"
    container_engine_desired_state: "teardown"
```

## Author Information

Maintained by **Jared W. Cook** as part of the core infrastructure and container management ecosystem.

## A second run leaves the containers alone (Docker)

A run that changes nothing keeps the running containers. They are made new, all of the stack's together, when:

- the Compose file, an `env_file` or an image changed: Docker Compose finds that itself (it then makes only the containers
  new that need it). An image that is built from a Dockerfile changes when the Dockerfile, a file it copies or a build
  argument changed, or when Docker's build cache was emptied;
- a configuration file changed that they read only when they start. Compose does not look into mounted files, so the role
  does. It finds every single file that is mounted read-only (`./app.conf:/etc/app.conf:ro`), and every file of a Compose
  `configs:` or `secrets:` entry. A file inside a mounted folder has to be named:

```yaml
- name: Bring up a proxy whose certificate lies in a mounted folder
  ansible.builtin.import_role:
    name: cookscodeinc.utils.container_engine
  vars:
    container_engine_project_src: "/opt/my-proxy"
    container_engine_desired_state: "present"
    container_engine_config_paths:
      - "/opt/my-proxy/tls/server.crt"
      - "/opt/my-proxy/tls/server.key"
```

Name only files that your role writes: one that the application changes itself would make the containers new at the next
run. The role compares the content, not times or owners. It keeps a checksum in `.container-engine-configuration` beside
the Compose file (root only), written after the start, so a run that stopped halfway is made good by the next one. The
first run that finds no such checksum makes the stack new once.

A container that runs but hangs is not restarted by a run that changes nothing.

Images built by the role carry no provenance attestation: it holds the time of the build, so with Docker's containerd
image store (the default of a new Docker 29) every build would be another image. The role sets
`BUILDX_NO_DEFAULT_ATTESTATIONS` for the Compose step. Images that are pulled keep theirs.

## Services that can be switched off (Docker)

When a service leaves the Compose file, Docker keeps its container running and its port open, on the next start and
also when the stack is removed. A role with an optional service sets `container_engine_remove_orphans: true` in each of
its calls (`present`, `absent`, `teardown`): Docker then removes the project's containers whose service is not in the
file any more. Named volumes stay.

```yaml
- name: Bring up the application without the service that was switched off
  ansible.builtin.import_role:
    name: cookscodeinc.utils.container_engine
  vars:
    container_engine_project_src: "/opt/my-app"
    container_engine_desired_state: "present"
    container_engine_remove_orphans: true
```

Docker finds these containers by the Compose project's name (`name:` in the Compose file, or else the folder's name).
Leave the option off when two stacks share that name: each would remove the other's containers. With Podman the role
stops when the option is on, because `podman-compose up` does not remove such containers.

## Old builds (Docker)

After every present run the project's dangling images are removed (`docker image prune --force --filter
label=com.docker.compose.project=<project>`): when a compose project rebuilds an image, the image it replaced is left
untagged but keeps the project's label. Only those are removed; images of other projects, tagged images and images in
use are never touched. (Podman Compose projects are not pruned by this role.)
