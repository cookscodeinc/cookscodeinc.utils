---
layout: "default"
title: "Developer Guide"
description: "Set up a contributor development workflow."
author: "Jared W. Cook"
nav_order: 3
parent: "Contribute"
---


## Developer guide

This guide helps you get started developing snap.

## Development Strategy

All Makefile commands are used in __ci/cd__ to ensure that if they pass locally they should also pass once pushed to github.

### 🐍️ Build environment (.venv)

``` shell
$ make install
```

### 🧬 Dependency Management (deptry)

```shell
$ make dependency-check
```

### 🛡️ Security Audit (pip-audit)

```shell
$ make security
```

### 🎨 Formatting (black)

```shell
$ make format-check
```

```shell
$ make format-fix
```

### 🔍 Linting (djlint, ruff, tomllint, & yaml-lint)

``` shell
$ make lint-check
```

``` shell
$ make lint-fix
```

### 🎓 Spellchecking (codespell)

```shell
$ make spellcheck
```

### 🧠 Typechecking (mypy)

``` shell
$ make typecheck
```

### 🧪 Testing (pytest)

``` shell
$ make test
```

### Local release preparation

```shell
$ make release
```

This prepares the collection locally without publishing. See the
[collection development guide](https://github.com/cookscodeinc/cookscodeinc.utils/blob/main/docs/development.md)
for live development and version-aware automated Galaxy publication.

### ❓ Build Help

``` shell
$ make help
```
