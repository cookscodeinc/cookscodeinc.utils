# Makefile for cookscodeinc.utils
#
# SPDX-FileCopyrightText: Copyright (c) 2025-2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
# --------------------------------------------------
# ⚙️ Environment Settings
# --------------------------------------------------
SHELL := /bin/bash
.SHELLFLAGS := -O globstar -c
# If V is set to '1' or 'y' on the command line,
# AT will be empty (verbose).  Otherwise, AT will
# contain '@' (quiet by default).  The '?' is a
# conditional assignment operator: it only sets V
# if it hasn't been set externally.
V ?= 0
CONTAINER_RUN_ARGS ?= --rm -it
ifeq ($(V),0)
    AT = @
else
    AT =
endif
# Detect if we are running inside GitHub Actions CI.
# GitHub sets the environment variable GITHUB_ACTIONS=true in workflows.
# We set CI=1 if running in GitHub Actions, otherwise CI=0 for local runs.
ifeq ($(GITHUB_ACTIONS),true)
CI := 1
else
CI := 0
endif
# Detect if we are running inside Cookiecutter (pre/post) hooks.
# Cookiecutter hooks are used to set the environment variable COOKIECUTTER_HOOKS=true.
# We set CC=1 if running in Cookiecutter hooks, otherwise CC=0 for standard runs.
COOKIECUTTER_RENDER_DIR := /tmp/rendered
ifeq ($(COOKIECUTTER_HOOKS),true)
CC := 1
else
CC := 0
endif
# --------------------------------------------------
# 🏗️ CI/CD Functions
# --------------------------------------------------
# Returns true when CI is off and gracefully moves through failed checks.
define run_ci_safe =
( $1 || \
	if [ "$(CI)" != "1" ]; then \
		echo "❌ process finished with error; continuing..."; \
		true; \
	else \
		echo "❌ process finished with error"; \
		exit 1; \
	fi \
)
endef
# cc_or_std:
#   Selects between Cookiecutter hook context and standard execution context.
#
#   If COOKIECUTTER_HOOKS=true, expands to the first argument (Cookiecutter render).
#   Otherwise, expands to the second argument (normal project execution).
#
#   Usage:
#     PROJECT_ROOT := $(call cc_or_std,$(COOKIECUTTER_RENDER_DIR),$(PWD))
cc_or_std = $(if $(filter true,$(COOKIECUTTER_HOOKS)),$(1),$(2))
# --------------------------------------------------
# ⚙️ Build Settings
# --------------------------------------------------
PROJECT_NAME := "utils"
PROJECT_SLUG := cookscodeinc.utils
DESCRIPTION := "Ansible utilities for assisting automation processes."
AUTHOR := "Jared W. Cook"
EMAIL := jcook3701+github@gmail.com
LICENSE := AGPL-3.0-or-later
COPYRIGHT := "Copyright (c) 2025-2026, Jared W. Cook"
VERSION := 1.0.0
RELEASE := v$(VERSION)
# --------------------------------------------------
# 🐙 Github Build Settings
# --------------------------------------------------
GITHUB_USER := "cookscodeinc"
GITHUB_REPO := $(GITHUB_USER)/$(PROJECT_SLUG)
# --------------------------------------------------
# 📁 Build Directories
# --------------------------------------------------
PROJECT_ROOT := $(CURDIR)
SRC_DIR := $(PROJECT_ROOT)/plugins
TEST_DIR := $(PROJECT_ROOT)/tests
CHANGELOG_DIR := $(PROJECT_ROOT)/changelogs
DOCS_DIR := $(PROJECT_ROOT)/docs
SPHINX_DIR := $(DOCS_DIR)/sphinx
JEKYLL_DIR := $(DOCS_DIR)/jekyll
README_GEN_DIR := $(JEKYLL_DIR)/tmp_readme
HEALTH_DIR := $(PROJECT_ROOT)/.github
HOOKS_DIR := $(PROJECT_ROOT)/hooks
PLAYBOOKS_DIR := $(PROJECT_ROOT)/playbooks
PLUGINS_DIR := $(SRC_DIR)
ROLES_DIR := $(PROJECT_ROOT)/roles
TESTS_DIR := $(TEST_DIR)
JEKYLL_SPHINX_DIR := $(JEKYLL_DIR)/sphinx
JEKYLL_AUTODOC_DIR := $(JEKYLL_DIR)/ansible-docs
CHANGELOG_RELEASE_DIR := $(CHANGELOG_DIR)/releases
# --------------------------------------------------
# 🍪 Template Directories
# --------------------------------------------------
COOKIE_DIR := {{ cookiecutter.project_slug }}
COOKIE_MACRO_DIR := $(COOKIE_DIR)/.cookiecutter_includes
RENDERED_COOKIE_DIR := /tmp/rendered
RENDERED_VENV_DIR := $(RENDERED_COOKIE_DIR)/**/.venv
# --------------------------------------------------
# 📄 Build Files
# --------------------------------------------------
CHANGELOG_FILE := $(CHANGELOG_DIR)/changelog.yml
CHANGELOG_RELEASE_FILE := $(CHANGELOG_DIR)/releases/$(RELEASE).md
README_FILE := $(PROJECT_ROOT)/README.md
AUTODOC_README_FILE := $(JEKYLL_AUTODOC_DIR)/ansible-autodoc.md
# --------------------------------------------------
# 🔗 Urls
# --------------------------------------------------
REPO_URL := https://github.com/cookscodeinc/cookscodeinc.utils
GITHUB_IO_URL := https://cookscodeinc.github.io/cookscodeinc.utils
# --------------------------------------------------
# 🐍 Python Settings
# --------------------------------------------------
DEPS := .
DEV_DEPS := .[dev]
DEV_DOCS := .[docs]
DEV_TOOLS := .[tools]
# --------------------------------------------------
# 🐍 Python Commands (venv, activate, pip)
# --------------------------------------------------
PYTHON_CMD := python3.11
VENV_DIR := $(PROJECT_ROOT)/.venv
ACTIVATE := source $(VENV_DIR)/bin/activate
PYTHON := $(ACTIVATE) && $(PYTHON_CMD)
# --------------------------------------------------
# 💎 Ruby Settings
# --------------------------------------------------
RUBY_VERSION := 3.3.0
GEMFILE := $(PROJECT_ROOT)/Gemfile
BUNDLE_PATH := $(PROJECT_ROOT)/vendor/bundle
# --------------------------------------------------
# 💎 Ruby Commands (bundler)
# --------------------------------------------------
BUNDLER := bundle
# --------------------------------------------------
# 🪐 Ansible Galaxy Settings
# --------------------------------------------------
GALAXY_NAMESPACE := cookscodeinc
GALAXY_COLLECTION := utils
GALAXY_PACKAGE_NAME := $(GALAXY_NAMESPACE).$(GALAXY_COLLECTION)
GALAXY_VERSION := $(VERSION)
GALAXY_AUTHOR := $(AUTHOR)
GALAXY_RELEASE := $(RELEASE)
GALAXY_PATH := $(PROJECT_ROOT)
TARBALL := $(GALAXY_NAMESPACE)-$(GALAXY_COLLECTION)-*.tar.gz
GALAXY_ARTIFACT := $(GALAXY_NAMESPACE)-$(GALAXY_COLLECTION)-$(GALAXY_VERSION).tar.gz
# --------------------------------------------------
# 📝 Changelog Generation (antsibull-changelog)
# --------------------------------------------------
ANTSIBULL_CHANGELOG := $(ACTIVATE) && antsibull-changelog
# --------------------------------------------------
# 🧬 Dependencies (deptry)
# --------------------------------------------------
DEPTRY := $(ACTIVATE) && deptry
# --------------------------------------------------
# 📚 Documentation (nutrimatic, jekyll, autodoc)
# --------------------------------------------------
NUTRIMATIC := $(PYTHON) -m nutrimatic
JEKYLL := $(MAKE) -C "$(JEKYLL_DIR)"
AUTODOC := $(ACTIVATE) && ansible-autodoc
# --------------------------------------------------
# 🎨 Formatting (black)
# --------------------------------------------------
BLACK := $(PYTHON) -m black
# --------------------------------------------------
# 🔍 Linting (ruff, tomllint, yamllint, ansible-lint, yamlfixer)
# --------------------------------------------------
RUFF := $(PYTHON) -m ruff
TOMLLINT := tomllint
YAMLLINT := $(PYTHON) -m yamllint
ANSIBLE_LINT := $(ACTIVATE) && pre-commit
YAMLFIXER := $(ACTIVATE) && yamlfixer
# --------------------------------------------------
# 📦 Packaging (pip, galaxy-importer)
# --------------------------------------------------
PIP := $(PYTHON) -m pip
GALAXY_IMPORTER := $(PYTHON) -m galaxy_importer.main
# --------------------------------------------------
# 🛠️ Setup (venv, ansible-galaxy)
# --------------------------------------------------
VENV := $(PYTHON_CMD) -m venv
ANSIBLE_GALAXY := $(ACTIVATE) && ansible-galaxy
# --------------------------------------------------
# 🎓 Spelling (codespell)
# --------------------------------------------------
CODESPELL := $(ACTIVATE) && codespell
# --------------------------------------------------
# 🛡️ Security (pip-audit)
# --------------------------------------------------
PIP_AUDIT := $(ACTIVATE) && pip-audit
# --------------------------------------------------
# 🧪 Testing (pytest)
# --------------------------------------------------
PYTEST := $(PYTHON) -m pytest
# --------------------------------------------------
# 🧠 Static Typing (mypy)
# --------------------------------------------------
MYPY := $(PYTHON) -m mypy
# --------------------------------------------------
# ⬆️ Upgrader (cookiecutter_project_upgrader)
# --------------------------------------------------
COOKIECUTTER_PROJECT_UPGRADER := $(ACTIVATE) && cookiecutter_project_upgrader
# --------------------------------------------------
# 🐙 Version Control (pre-commit, git, github)
# --------------------------------------------------
PRE_COMMIT := $(ACTIVATE) && pre-commit
GIT := git
GITHUB := gh
# --------------------------------------------------
# 🔖 Versioning (bumpversion)
# --------------------------------------------------
BUMPVERSION := $(ACTIVATE) && bump-my-version
# --------------------------------------------------
# Functions
# --------------------------------------------------
# Finds files of a given extension or "*" (all files) under a directory,
# skipping VENV_DIR and template markers like {{ }}.
define get_files_by_extension
	find $(1) -name "$(2)" \
		! -path "$(VENV_DIR)/*" \
		! -path "$(RENDERED_VENV_DIR)/*" \
		! -path "*{{*" \
		! -path "*}}*" \
		! -name "__init__.j2" \
		-print0
endef

JINJA_FILE_LIST := ( \
		$(call get_files_by_extension,$(PROJECT_ROOT),*.j2); \
		$(call get_files_by_extension,$(RENDERED_COOKIE_DIR),*.j2) \
	)
TOML_FILE_LIST := 	( \
		$(call get_files_by_extension,$(PROJECT_ROOT),*.toml); \
		$(call get_files_by_extension,$(RENDERED_COOKIE_DIR),*.toml) \
	)
# --------------------------------------------------
# ⚙️ Phony
# --------------------------------------------------
.PHONY: \
    changelog-lint changelog update-changelog \
    deptry-check galaxy-install deps-check \
    nutrimatic-readme jekyll-build jekyll-serve jekyll-clean autodoc-hack autodoc autodocs-front-matter docs-build docs-serve \
    black-check black-fix ruff-format ruff-format-check format-check format-fix \
    git-check git-branch github-check github-repo-view \
    ruff-lint-check ruff-lint-fix tomllint-check yamllint-check ansible-lint-check yaml-formatter-fix lint-check lint-fix \
    pip-install galaxy-build galaxy-import \
    galaxy-publish git-push github-release \
    venv-create git-init git-remote github-auth \
    codespell-check spelling-check \
    pip-audit-run security-check \
    pytest-run test-run \
    mypy-check typing-check \
    cookiecutter_project_upgrader-run \
    pre-commit-init galaxy-init git-status git-stage git-commit \
    bumpversion-patch bumpversion-minor bumpversion-major git-tag
# --------------------------------------------------
# 📝 Changelog Generation (changelog-lint, changelog, update-changelog)
# --------------------------------------------------
changelog-lint: ## Manage collection changelog fragments and releases.
	$(AT)echo "Running changelog-lint"
	$(AT)$(ANTSIBULL_CHANGELOG) lint
	$(AT)echo "changelog-lint complete!"

changelog: changelog-lint ## Manage collection changelog fragments and releases.
	$(AT)echo "Running changelog"
	$(AT)$(ANTSIBULL_CHANGELOG) release --version $(GALAXY_VERSION) $(CHANGELOG_RELEASE_ARGS) && $(ANTSIBULL_CHANGELOG) generate
	$(AT)echo "changelog complete!"

update-changelog: ## Manage collection changelog fragments and releases.
	$(AT)echo "Running update-changelog"
	$(AT)$(ANTSIBULL_CHANGELOG) generate
	$(AT)echo "update-changelog complete!"
# --------------------------------------------------
# 🧬 Dependencies (deptry-check, galaxy-install)
# --------------------------------------------------
deptry-check: ## Finds unused, missing, and transitive dependencies in Python projects.
	$(AT)echo "Running 🧬 Checking Python dependency health with Deptry..."
	$(AT)$(DEPTRY) --optional-dependencies-dev-groups dev,tools,docs $(SRC_DIR)
	$(AT)echo "✅ Finished checking for dependency issues!"

galaxy-install: ## Install the local collection archive.
	$(AT)echo "Running 📦 Installing the local collection archive..."
	$(AT)test -f "$(GALAXY_ARTIFACT)" && $(ANSIBLE_GALAXY) collection install "$(GALAXY_ARTIFACT)" --pre --force
	$(AT)echo "✅ Collection installed!"

deps-check: deptry-check ## Run all Dependencies check tasks.
# --------------------------------------------------
# 📚 Documentation (nutrimatic-readme, jekyll-build, jekyll-serve, jekyll-clean, autodoc-hack, autodoc, autodocs-front-matter)
# --------------------------------------------------
nutrimatic-readme: ## Automated documentation assistant for Jinja and Jekyll templates.
	$(AT)echo "Running ☕ Nutri-Matic readme generator..."
	$(AT)$(NUTRIMATIC) build readme "$(JEKYLL_DIR)" "$(README_FILE)" --tmp-dir "$(README_GEN_DIR)" --jekyll-cmd 'printf "%s\n" "include: [README.md]" "markdown_ext: markdown" > .readme-config.yml && BUNDLE_GEMFILE="$(JEKYLL_DIR)/Gemfile" bundle exec jekyll build --quiet --config _config.yml,.readme-config.yml'
	$(AT)sed -i 's|^  Edit .*/docs/jekyll/README[.]md instead[.]|  Edit docs/jekyll/README.md instead.|' "$(README_FILE)"
	$(AT)echo "✅ Nutri-Matic documentation generation complete!"

jekyll-build: ## A Ruby-based static site generator for project documentation.
	$(AT)echo "Running 🚀 Building Jekyll site in $(DOCS_DIR)..."
	$(AT)$(JEKYLL) -j1 all
	$(AT)echo "✅ Jekyll build complete!"

jekyll-serve: ## A Ruby-based static site generator for project documentation.
	$(AT)echo "Running 🌐 Starting local Jekyll server..."
	$(AT)$(JEKYLL) run
	$(AT)echo "🛑 Jekyll server stopped."

jekyll-clean: ## A Ruby-based static site generator for project documentation.
	$(AT)echo "Running 🧹 Cleaning Jekyll build artifacts..."
	$(AT)$(JEKYLL) clean
	$(AT)echo "✅ Jekyll workspace cleaned!"

autodoc-hack: ## Build Ansible collection documentation.
	$(AT)echo "Running autodoc-hack"
	$(AT)sed -i 's|yaml.load(yaml_file)|yaml.load(yaml_file, Loader=yaml.SafeLoader)|' "$(VENV_DIR)/lib/$(PYTHON_CMD)/site-packages/ansibleautodoc/Annotation.py"
	$(AT)echo "autodoc-hack complete!"

autodoc: ## Build Ansible collection documentation.
	$(AT)echo "Running autodoc"
	$(AT)$(AUTODOC) "$(GALAXY_PATH)" -o "$(JEKYLL_AUTODOC_DIR)" && mv "$(JEKYLL_AUTODOC_DIR)/README.md" "$(AUTODOC_README_FILE)"
	$(AT)$(MAKE) autodocs-front-matter
	$(AT)echo "autodoc complete!"

autodocs-front-matter: ## Build Ansible collection documentation.
	$(AT)echo "Running autodocs-front-matter"
	$(AT)$(PYTHON) -m nutrimatic build add-yaml-front-matter "$(JEKYLL_AUTODOC_DIR)" --project $(GALAXY_PACKAGE_NAME)
	$(AT)echo "autodocs-front-matter complete!"

docs-build: jekyll-build ## Run all Documentation build tasks.

docs-serve: jekyll-serve ## Run all Documentation serve tasks.
# --------------------------------------------------
# 🎨 Formatting (black-check, black-fix, ruff-format, ruff-format-check)
# --------------------------------------------------
black-check: ## The uncompromising Python code formatter.
	$(AT)echo "Running 🔍 Checking Python code style with Black..."
	$(AT)$(call run_ci_safe, $(BLACK) --check $(SRC_DIR) $(TEST_DIR))
	$(AT)echo "✅ Style check complete!"

black-fix: ## The uncompromising Python code formatter.
	$(AT)echo "Running 🎨 Formatting Python code with Black..."
	$(AT)$(BLACK) $(SRC_DIR) $(TEST_DIR)
	$(AT)echo "✨ Code formatting complete!"

ruff-format: ## An extremely fast Python linter and code formatter, written in Rust.
	$(AT)echo "Running 🎨 Formatting Python code with Ruff..."
	$(AT)$(RUFF) format --config pyproject.toml $(SRC_DIR) $(TEST_DIR)
	$(AT)echo "✨ Ruff formatting complete!"

ruff-format-check: ## An extremely fast Python linter and code formatter, written in Rust.
	$(AT)echo "Running 🔍 Verifying Python code format with Ruff..."
	$(AT)$(RUFF) format --config pyproject.toml --check $(SRC_DIR) $(TEST_DIR)
	$(AT)echo "✅ Ruff format check complete!"

format-check: black-check ## Run all Formatting check tasks.

format-fix: black-fix ## Run all Formatting fix tasks.
# --------------------------------------------------
# ℹ️ Information (git-check, git-branch, github-check, github-repo-view)
# --------------------------------------------------
git-check: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 🔍 Checking Git version..."
	$(AT)$(GIT) --version
	$(AT)echo "✅ Git version check complete!"

git-branch: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 🔍 Identifying current branch..."
	$(AT)$(GIT) rev-parse --abbrev-ref HEAD
	$(AT)echo "✅ Branch identified!"

github-check: ## GitHub’s official command line tool for repository and release management.
	$(AT)echo "Running 🔍 Checking GitHub CLI version..."
	$(AT)$(GITHUB) --version
	$(AT)echo "✅ GitHub CLI version check complete!"

github-repo-view: ## GitHub’s official command line tool for repository and release management.
	$(AT)echo "Running 🌐 Opening GitHub repository in browser..."
	$(AT)$(GITHUB) repo view --web
	$(AT)echo "✅ Repository opened!"
# --------------------------------------------------
# 🔍 Linting (ruff-lint-check, ruff-lint-fix, tomllint-check, yamllint-check, ansible-lint-check, yaml-formatter-fix)
# --------------------------------------------------
ruff-lint-check: ## An extremely fast Python linter and code formatter, written in Rust.
	$(AT)echo "Running 🔍 Running Ruff style and logic check..."
	$(AT)$(RUFF) check $(SRC_DIR) $(TEST_DIR)
	$(AT)echo "✅ Finished Ruff check of Python code!"

ruff-lint-fix: ## An extremely fast Python linter and code formatter, written in Rust.
	$(AT)echo "Running 🛠️  Applying Ruff automated fixes..."
	$(AT)$(RUFF) check --fix --show-files $(SRC_DIR) $(TEST_DIR)
	$(AT)echo "✨ Ruff fixes applied successfully!"

tomllint-check: ## Linting and validation for TOML configuration files.
	$(AT)echo "Running 🔍 Running Tomllint on project configuration..."
	$(AT)$(ACTIVATE) && find "$(PROJECT_ROOT)" -name '*.toml' ! -path "$(VENV_DIR)/*" -print0 | xargs -0 -r -n 1 $(TOMLLINT)
	$(AT)echo "✅ Finished linting check of toml files with Tomllint!"

yamllint-check: ## A linter for YAML files that checks for syntax validity and style.
	$(AT)echo "Running 🔍 Running Yamllint check on YAML files..."
	$(AT)$(YAMLLINT) .
	$(AT)echo "✅ Finished linting check of yaml files with yamllint!"

ansible-lint-check: ## Best practices linter for Ansible playbooks and roles.
	$(AT)echo "Running 🔍 Running Ansible Lint for best practices check..."
	$(AT)$(call run_ci_safe, $(ANSIBLE_LINT) run ansible-lint --all-files --hook-stage manual)
	$(AT)echo "✅ Ansible Linting complete!"

yaml-formatter-fix: ## Check YAML formatting without changing files.
	$(AT)echo "Running yaml-formatter-fix"
	$(AT)$(ACTIVATE) && find "$(PROJECT_ROOT)" -type f \( -name '*.yaml' -o -name '*.yml' \) ! -path "$(VENV_DIR)/*" -print0 | xargs -0 -r yamlfixer --config-file .yamllint --nochange --summary
	$(AT)echo "yaml-formatter-fix complete!"

lint-check: ruff-lint-check tomllint-check yamllint-check ansible-lint-check ## Run all Linting check tasks.

lint-fix: ruff-lint-fix ## Run all Linting fix tasks.
# --------------------------------------------------
# 📦 Packaging (pip-install, galaxy-build, galaxy-import)
# --------------------------------------------------
pip-install: ## The standard package installer for Python.
	$(AT)echo "Running 📦 Installing project dependencies and development tools..."
	$(AT)$(PIP) install --upgrade pip setuptools wheel && $(PIP) install -e "$(DEV_DEPS)" && $(PIP) install -e "$(DEV_TOOLS)" && $(PIP) install -e "$(DEV_DOCS)"
	$(AT)echo "✅ Dependencies installed successfully!"

galaxy-build: ## Build the collection artifact (tarball) for publishing.
	$(AT)echo "Running 🏗️ Building Ansible collection artifact..."
	$(AT)$(ANSIBLE_GALAXY) collection build "$(GALAXY_PATH)" --force
	$(AT)echo "✅ Collection build complete!"

galaxy-import: ## Validate the local collection archive.
	$(AT)echo "Running galaxy-import"
	$(AT)$(GALAXY_IMPORTER) "$(GALAXY_ARTIFACT)"
	$(AT)echo "galaxy-import complete!"
# --------------------------------------------------
# 🚀 Release (galaxy-publish, git-push, github-release)
# --------------------------------------------------
galaxy-publish: ## Upload the collection to Ansible Galaxy.
	$(AT)echo "Running 🚢 Publishing collection to Ansible Galaxy..."
	$(AT)test -f "$(GALAXY_ARTIFACT)" && $(if $(strip $(GALAXY_PUBLISH_COMMAND)),$(ACTIVATE) && $(GALAXY_PUBLISH_COMMAND),$(ANSIBLE_GALAXY) collection publish) "$(GALAXY_ARTIFACT)"
	$(AT)echo "✅ Publishing complete!"

git-push: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 🚀 Pushing tag $(RELEASE) to origin..."
	$(AT)$(GIT) push origin $(RELEASE)
	$(AT)echo "✅ Push complete!"

github-release: ## GitHub’s official command line tool for repository and release management.
	$(AT)echo "Running 🚀 Creating GitHub release for $(RELEASE)..."
	$(AT)$(GITHUB) release create $(RELEASE) --generate-notes
	$(AT)echo "✅ GitHub release created!"
# --------------------------------------------------
# 🛠️ Setup (venv-create, git-init, git-remote, github-auth)
# --------------------------------------------------
venv-create: ## Creation of virtual environments for Python package isolation.
	$(AT)echo "Running 🐍 Creating Python virtual environment..."
	$(AT)$(VENV) $(VENV_DIR)
	$(AT)echo "✅ Virtual environment created successfully!"

git-init: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 📁 Initializing new Git repository..."
	$(AT)if [ ! -e .git ]; then $(GIT) init -b main && $(GIT) add --all && $(GIT) commit -m 'chore(init): initial commit'; fi
	$(AT)echo "✅ Repository initialized!"

git-remote: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 🌐 Adding remote origin..."
	$(AT)$(GIT) remote add origin https://github.com/cookscodeinc/cookscodeinc.utils.git
	$(AT)echo "✅ Remote added!"

github-auth: ## GitHub’s official command line tool for repository and release management.
	$(AT)echo "Running 🔐 Checking GitHub authentication status..."
	$(AT)$(GITHUB) auth status
	$(AT)echo "✅ Authentication check complete!"
# --------------------------------------------------
# 🎓 Spelling (codespell-check)
# --------------------------------------------------
codespell-check: ## Fix common misspellings in text files and source code.
	$(AT)echo "Running 🎓 Checking Spelling (codespell) across project..."
	$(AT)$(call run_ci_safe, $(CODESPELL))
	$(AT)echo "✅ Finished spellcheck!"

spelling-check: codespell-check ## Run all Spelling check tasks.
# --------------------------------------------------
# 🛡️ Security (pip-audit-run)
# --------------------------------------------------
pip-audit-run: ## Scans Python environments for packages with known vulnerabilities.
	$(AT)echo "Running 🛡️ Running security audit on Python dependencies..."
	$(AT)$(call run_ci_safe, $(PIP_AUDIT))
	$(AT)echo "✅ Finished security audit!"

security-check: pip-audit-run ## Run all Security check tasks.
# --------------------------------------------------
# 🧪 Testing (pytest-run)
# --------------------------------------------------
pytest-run: ## A framework that makes it easy to write small, readable tests.
	$(AT)echo "Running 🧪 Running Python tests with Pytest..."
	$(AT)$(call run_ci_safe, $(PYTEST) --suppress-no-test-exit-code)
	$(AT)echo "✅ Python tests complete!"

test-run: pytest-run ## Run all Testing run tasks.
# --------------------------------------------------
# 🧠 Static Typing (mypy-check)
# --------------------------------------------------
mypy-check: ## Optional static typing for Python using PEP 484 annotations.
	$(AT)echo "Running 🧠 Checking Python types with MyPy..."
	$(AT)$(call run_ci_safe, $(MYPY) '.')
	$(AT)echo "✅ Python typecheck complete!"

typing-check: mypy-check ## Run all Static Typing check tasks.
# --------------------------------------------------
# ⬆️ Upgrader (cookiecutter_project_upgrader-run)
# --------------------------------------------------
cookiecutter_project_upgrader-run: ## Syncs the project with the latest version of its parent template.
	$(AT)echo "Running 🍪 Upgrading project from initial cookiecutter template..."
	$(AT)$(COOKIECUTTER_PROJECT_UPGRADER) --context-file $(DOCS_DIR)/cookiecutter_input.json --upgrade-branch main --merge-now false --push-template-branch-changes false
	$(AT)echo "✅ Finished project upgrade!"
# --------------------------------------------------
# 🐙 Version Control (pre-commit-init, galaxy-init, git-status, git-stage, git-commit)
# --------------------------------------------------
pre-commit-init: ## A framework for managing and maintaining multi-language pre-commit hooks.
	$(AT)echo "Running ⚓ Installing pre-commit hooks and specialized hook-types..."
	$(AT)$(PRE_COMMIT) install --install-hooks && $(PRE_COMMIT) install --hook-type pre-commit --hook-type commit-msg
	$(AT)echo "✅ pre-commit dependencies and hooks installed!"

galaxy-init: ## Initialize a new Ansible collection structure.
	$(AT)echo "Running 🌌 Initializing Ansible collection structure..."
	$(AT)$(ANSIBLE_GALAXY) collection init "$(GALAXY_PACKAGE_NAME)"
	$(AT)echo "✅ Collection structure initialized!"

git-status: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 🔍 Checking repository status..."
	$(AT)$(GIT) status
	$(AT)echo "✅ Status check complete!"

git-stage: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 📥 Staging all changes..."
	$(AT)$(GIT) add -A
	$(AT)echo "✅ Changes staged!"

git-commit: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 💾 Committing initial project structure..."
	$(AT)$(GIT) commit -m 'chore(init): initial commit'
	$(AT)echo "✅ Initial commit created!"
# --------------------------------------------------
# 🔖 Versioning (bumpversion-patch, bumpversion-minor, bumpversion-major, git-tag)
# --------------------------------------------------
bumpversion-patch: ## Version bumping tool with Git tagging support.
	$(AT)echo "Running 🔖 Updating $(PROJECT_NAME) patch version from $(VERSION)..."
	$(AT)$(BUMPVERSION) bump --verbose patch
	$(AT)echo "✅ Patch version update complete!"

bumpversion-minor: ## Version bumping tool with Git tagging support.
	$(AT)echo "Running 🔖 Updating $(PROJECT_NAME) minor version from $(VERSION)..."
	$(AT)$(BUMPVERSION) bump --verbose minor
	$(AT)echo "✅ Minor version update complete!"

bumpversion-major: ## Version bumping tool with Git tagging support.
	$(AT)echo "Running 🔖 Updating $(PROJECT_NAME) major version from $(VERSION)..."
	$(AT)$(BUMPVERSION) bump --verbose major
	$(AT)echo "✅ Major version update complete!"

git-tag: ## Distributed version control system for tracking changes in source code.
	$(AT)echo "Running 🔖 Creating Git tag for $(RELEASE)..."
	$(AT)$(GIT) tag -a $(RELEASE) -m 'Release $(RELEASE)'
	$(AT)echo "✅ Git tag created!"

    # --------------------------------------------------
# Compatibility targets (existing CI, hooks and project commands)
# --------------------------------------------------
.DEFAULT_GOAL := all
.PHONY: all venv python-install pre-commit pre-release list-folders
list-folders:
	$(AT)printf "src: %s\nTests: %s\n" "$(SRC_DIR)" "$(TEST_DIR)"
.PHONY: git-dependency-check
git-dependency-check: git-check
.PHONY: gh-dependency-check
gh-dependency-check: github-check
venv: venv-create
pip-install: venv-create
python-install: pip-install
.PHONY: project-upgrade
project-upgrade: cookiecutter_project_upgrader-run
.PHONY: dependency-check
dependency-check: deps-check
.PHONY: security
security: security-check
.PHONY: black-formatter-check
black-formatter-check: black-check
.PHONY: black-formatter-fix
black-formatter-fix: black-fix
.PHONY: toml-lint-check
toml-lint-check: tomllint-check
.PHONY: yaml-lint-check
yaml-lint-check: yamllint-check
.PHONY: spellcheck
spellcheck: spelling-check
.PHONY: typecheck
typecheck: typing-check
.PHONY: test
test: test-run
.PHONY: readme
readme: nutrimatic-readme
.PHONY: bump-version-patch
bump-version-patch: bumpversion-patch
.PHONY: git-release release
git-release:
	$(AT)$(MAKE) git-tag
	$(AT)$(MAKE) git-push
	$(AT)$(MAKE) github-release
release:
	$(AT)$(MAKE) pre-release
# Keep setup and checks sequential even when make is invoked with -j.
all: python-install
	$(AT)$(MAKE) lint-check
	$(AT)$(MAKE) typecheck
	$(AT)$(MAKE) spellcheck
	$(AT)$(MAKE) test
	$(AT)$(MAKE) build-docs
pre-commit:
	$(AT)$(MAKE) test
	$(AT)$(MAKE) security
	$(AT)$(MAKE) dependency-check
	$(AT)$(MAKE) format-fix
	$(AT)$(MAKE) lint-check
	$(AT)$(MAKE) spellcheck
	$(AT)$(MAKE) typecheck
pre-release:
	$(AT)$(MAKE) clean
	$(AT)$(MAKE) python-install
	$(AT)$(MAKE) pre-commit
	$(AT)$(MAKE) build-docs
	$(AT)$(MAKE) changelog
	$(AT)$(MAKE) galaxy-build


# --------------------------------------------------
# 📚 Documentation (Sphinx + Jekyll + nutrimatic)
# --------------------------------------------------
.PHONY: sphinx
sphinx:
	$(AT)$(ACTIVATE) && $(MAKE) -C "$(SPHINX_DIR)" all PUBLISHDIR="$(JEKYLL_DIR)/sphinx"
jekyll-build: sphinx
ruby-install:
	$(AT)$(MAKE) -C "$(JEKYLL_DIR)" ruby-install
jekyll: jekyll-build
run-docs: jekyll-serve
nutrimatic-readme: jekyll-build
.PHONY: build-docs
build-docs: sphinx jekyll nutrimatic-readme
	$(AT)$(GIT) add "$(DOCS_DIR)"
	$(AT)$(GIT) add "$(README_FILE)"

# --------------------------------------------------
# 🧹 Clean artifacts
# --------------------------------------------------
clean-docs:
	$(AT)echo "🧹 Cleaning documentation artifacts..."
	$(AT)if [ -d "$(SPHINX_DIR)" ]; then $(MAKE) -C "$(SPHINX_DIR)" clean; fi
	$(AT)if [ -d "$(JEKYLL_DIR)" ]; then $(MAKE) -C "$(JEKYLL_DIR)" clean; fi
	$(AT)echo "✅ Cleaned documentation artifacts..."

clean-build:
	$(AT)echo "🧹 Cleaning build artifacts..."
	$(AT)rm -rf build dist *.egg-info
	$(AT)for dir in "$(SRC_DIR)" "$(TEST_DIR)"; do if [ -d "$$dir" ]; then find "$$dir" -name "__pycache__" -type d -exec rm -rf {} +; fi; done
	$(AT)-[ -d "$(VENV_DIR)" ] && rm -r $(VENV_DIR)
	$(AT)echo "🧹 Cleaned build artifacts."

clean: clean-docs clean-build
# --------------------------------------------------
# ❓ Help
# --------------------------------------------------
help: ## Show this help message.
	$(AT)printf "📦 \033[1m%s Makefile\033[0m\n\n" "$(PROJECT_NAME)"
	$(AT)grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-30s\033[0m %s\n", $$1, $$2}'
	$(AT)printf "\n\033[1mOptions:\033[0m\n"
	$(AT)printf "  \033[36m%-30s\033[0m %s\n" "V=1" "Enable verbose output (show all commands)"
	$(AT)printf "  \033[36m%-30s\033[0m %s\n" "make -s" "Run completely silently (suppress output)"


# --------------------------------------------------
# Collection compatibility and lifecycle
# --------------------------------------------------
# Opt-in local collection development. Never modify installed collections.
GALAXY_DEV_PATH ?= $(HOME)/.ansible/collections-dev
GALAXY_TEST_PATH ?= $(HOME)/.ansible/collections-test
GALAXY_DEV := $(PYTHON_CMD) "$(PROJECT_ROOT)/.github/scripts/collection_dev.py"
GALAXY_DEV_ARGS := "$(GALAXY_DEV_PATH)" "$(GALAXY_NAMESPACE)" "$(GALAXY_COLLECTION)" "$(PROJECT_ROOT)"

.PHONY: setup galaxy-dev galaxy-dev-env galaxy-dev-shell galaxy-dev-unlink galaxy-test-install galaxy-test-env galaxy-test-shell
setup: ## Install project tools and link the live development collection.
	$(AT)$(MAKE) python-install
	$(AT)$(MAKE) galaxy-dev

galaxy-dev: ## Link the current checkout into the development collection path.
	$(AT)$(GALAXY_DEV) link $(GALAXY_DEV_ARGS)

galaxy-dev-env: ## Print shell activation for live development collections.
	$(AT)$(GALAXY_DEV) env $(GALAXY_DEV_ARGS)

galaxy-dev-shell: ## Start a shell using live collections and project tools.
	$(AT)$(ACTIVATE) && env_setup=$$($(GALAXY_DEV) env $(GALAXY_DEV_ARGS)) && eval "$$env_setup" && exec /bin/bash --noprofile --norc -i

galaxy-dev-unlink: ## Remove only this checkout's development link.
	$(AT)$(GALAXY_DEV) unlink $(GALAXY_DEV_ARGS)

galaxy-test-install: ## Build and install the artifact in an isolated test path.
	$(AT)$(MAKE) galaxy-build
	$(AT)$(MAKE) galaxy-import
	$(AT)$(ANSIBLE_GALAXY) collection install "$(GALAXY_ARTIFACT)" -p "$(GALAXY_TEST_PATH)" --no-deps --force

galaxy-test-env: ## Print shell activation for installed test artifacts.
	$(AT)$(GALAXY_DEV) test-env "$(GALAXY_TEST_PATH)" "$(GALAXY_NAMESPACE)" "$(GALAXY_COLLECTION)" "$(PROJECT_ROOT)"

galaxy-test-shell: galaxy-test-install ## Build, install and start a test shell.
	$(AT)$(ACTIVATE) && env_setup=$$($(MAKE) -s galaxy-test-env) && eval "$$env_setup" && exec /bin/bash --noprofile --norc -i

CHANGELOG_UPDATE_EXISTING ?= 0
ifeq ($(CHANGELOG_UPDATE_EXISTING),1)
CHANGELOG_RELEASE_ARGS := --update-existing
endif

.PHONY: list-python-folders changelog-release clean-collection-docs clean-collection-build clean-tests
version: ## Display collection metadata
	$(AT)echo "$(GALAXY_PACKAGE_NAME)"
	$(AT)echo "author: $(GALAXY_AUTHOR)"
	$(AT)echo "version: $(GALAXY_VERSION)"

list-python-folders: list-folders
python-install: pip-install
	$(AT)$(MAKE) autodoc-hack
git-init: git-dependency-check
pre-commit-init: git-dependency-check
git-release: git-dependency-check gh-dependency-check
changelog-release: changelog
jekyll-build: autodoc
build-docs: autodoc
clean-docs: clean-collection-docs
clean-collection-docs:
	$(AT)rm -rf "$(JEKYLL_SPHINX_DIR)" "$(JEKYLL_AUTODOC_DIR)"

clean-build: clean-collection-build
clean-collection-build:
	$(AT)rm -f $(TARBALL)

clean-tests:
	$(AT)rm -f importer_result.json

clean: clean-tests


# Manual publication uses the normal Ansible environment. An operator may
# select a private publishing adapter without committing workstation settings.
GALAXY_PUBLISH_COMMAND ?=

# Independent package preparation; existing manual Galaxy commands remain intact.
.PHONY: package-galaxy release-plan release-prepare
package-galaxy:
	$(AT)test -n "$$RELEASE_OUTPUT"
	$(AT)$(PYTHON) .github/scripts/build_candidate.py --current-version $(VERSION) --output "$$RELEASE_OUTPUT"
release-plan:
	$(AT)python3 .github/scripts/release_plan.py --baseline "$$RELEASE_BASELINE" --published-version "$$PUBLISHED_VERSION" --current-version $(VERSION)

release-prepare:
	$(AT)test -n "$$RELEASE_OUTPUT"
	$(AT)$(PYTHON) .github/scripts/release_prepare.py --baseline "$$RELEASE_BASELINE" --published-version "$$PUBLISHED_VERSION" --current-version $(VERSION) --output "$$RELEASE_OUTPUT"

# Read-only Molecule contracts and opt-in runtime scenarios.
ROLE ?=

.PHONY: molecule-contracts molecule-test molecule-runtime molecule-init
molecule-contracts: ## Verify every role contract without changing the host.
	$(AT)$(ACTIVATE) && python tests/molecule/run.py

molecule-test: ## Verify one role contract (ROLE=<role>).
	$(AT)$(ACTIVATE) && python tests/molecule/run.py --role "$(ROLE)"

molecule-runtime: ## Test a role on explicitly supplied disposable SSH targets.
	$(AT)$(ACTIVATE) && python tests/molecule/run.py --role "$(ROLE)" --runtime

molecule-init: ## Add missing scenarios to a role (ROLE=<role>).
	$(AT)$(ACTIVATE) && python tests/molecule/scaffold.py --role "$(ROLE)"
