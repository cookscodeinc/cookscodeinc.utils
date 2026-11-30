<!--
  Auto-generated file. Do not edit directly.
  Edit docs/jekyll/README.md instead.
  Run ```make readme``` to regenerate this file
-->
# utils

[![License](https://img.shields.io/github/license/cookscodeinc/cookscodeinc.utils)](https://github.com/cookscodeinc/cookscodeinc.utils/blob/main/LICENSE.md)
[![Deploy website](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/jekyll-gh-pages.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/jekyll-gh-pages.yml)

**Author:** Jared W. Cook
**Version:** 1.0.0
**Website:** [https://cookscodeinc.github.io/cookscodeinc.utils](https://cookscodeinc.github.io/cookscodeinc.utils)

## Overview

Ansible utilities for assisting automation processes.

## Getting started

Install the collection from Ansible Galaxy once the new namespace is published:

```bash
ansible-galaxy collection install cookscodeinc.utils
```

- [Requirements](https://cookscodeinc.github.io/cookscodeinc.utils/manual/setup-guide/requirements)
- [Installation guide](https://cookscodeinc.github.io/cookscodeinc.utils/manual/introduction/installation-guide)

## CI/CD checks

- [![dependency-check](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/dependency-check.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/dependency-check.yml)
- [![format-check](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/format-check.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/format-check.yml)
- [![lint-check](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/lint-check.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/lint-check.yml)
- [![security-audit](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/security-audit.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/security-audit.yml)
- [![spellcheck](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/spellcheck.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/spellcheck.yml)
- [![tests](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/tests.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/tests.yml)
- [![typecheck](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/typecheck.yml/badge.svg)](https://github.com/cookscodeinc/cookscodeinc.utils/actions/workflows/typecheck.yml)

## Documentation

The complete utils documentation is available on the [project website](https://cookscodeinc.github.io/cookscodeinc.utils).


## Contributing

Issues and pull requests are welcome in the [GitHub repository](https://github.com/cookscodeinc/cookscodeinc.utils).

## License

Copyright (c) 2025-2026, Jared W. Cook

This project is licensed under the **AGPL-3.0-or-later License**. See the [LICENSE](https://github.com/cookscodeinc/cookscodeinc.utils/blob/main/LICENSE.md) file for the full license text.

SPDX-License-Identifier: AGPL-3.0-or-later

## Local development

With Docker and the Compose plugin installed, run from the repository root:

```bash
make -C docs/jekyll run
```

Open [http://localhost:4000/cookscodeinc.utils/](http://localhost:4000/cookscodeinc.utils/).
The preview uses Ruby 3.3 in a container, mounts the site source read-only,
and reloads the browser when files change. No host Ruby is required.
The container uses your local user and group IDs to read private checkouts
without changing file permissions.
The first image build installs the gems; the pinned remote theme requires
network access. Existing Gemfile.lock dependencies are preserved. For a
new site without a lockfile, gems are resolved inside the image.

Press Ctrl+C to stop the server, or use `make -C docs/jekyll stop` to remove its container
and network. Stop one preview before starting another on the same ports.
For native development with Ruby 3.3, use `make -C docs/jekyll ruby-install` and
`make -C docs/jekyll jekyll-serve`.
