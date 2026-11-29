---
layout: default
title: "Changelog"
parent: Developer Resources
---

# Changelog workflow

Include a new YAML fragment under `changelogs/fragments/` in each feature
pull request targeting `develop`. Use a unique descriptive filename and the
appropriate Antsibull category. For example:

```yaml
---
bugfixes:
  - Correct the package installation check.
```

The read-only changelog check validates fragments before merge. Maintainers
may apply the `skip-changelog` label to changes that need no release note.
Promotion pull requests to `main` reuse the existing fragments and do not
require another note. No workflow commits directly to protected branches.

Before publishing a new version, synchronize the integration branch, set the
intended version using the existing version workflow, then run:

```bash
make changelog-lint
make changelog
```

Review and commit `changelogs/changelog.yml`, `CHANGELOG.rst` and consumed
fragments as part of the release preparation. For an existing unpublished
version only, use `make changelog CHANGELOG_UPDATE_EXISTING=1`.
Never update an already published version.

`make update-changelog` regenerates release notes from the recorded history
without consuming pending fragments. The main branch workflow validates the
fragments and checks the generated notes against the committed files; it does
not publish or commit release changes. The separate Galaxy publishing
workflow publishes only an unpublished, finalized version when the
repository variable GALAXY_AUTO_PUBLISH is enabled.
