================================
cookscodeinc utils Release Notes
================================

.. contents:: Topics

v1.0.0
======

Release Summary
---------------

This is the initial release of the cookscodeinc.utils collection. Ansible utilities for assisting automation processes.

Minor Changes
-------------

- Add Molecule role contract scenarios and opt-in disposable-target runtime tests.
- Implement checksum-verified ISO downloads and safe removal with guarded Molecule coverage.
- Mirror validated Galaxy collection archives and checksums to GitHub Releases when enabled.
- Preview project documentation locally with Docker Compose and live reload.
- Reconcile shared development tooling, protected CLA storage, documentation, and Galaxy publication.
- Reconcile the Autobuild input contract, derived variables and Make, CMake and Meson build pipelines.
- Resolve the build account through passwd and preserve legacy source build inputs.
- Use the shared Cook's Code, Inc. spelling dictionary and align development dependencies with the collection template.

Breaking Changes / Porting Guide
--------------------------------

- Use the cookscodeinc namespace and updated fully qualified collection names.
- Use the documented Autobuild build options instead of the unused action switches.

Bugfixes
--------

- Keep Ansible lint dependencies compatible with Python 3.11.

New Plugins
-----------

Test
~~~~

- cookscodeinc.utils.list - Verify if a variable is a native Python list.

New Modules
-----------

- cookscodeinc.utils.ansible_doc_gen - Generate markdown documentation from Ansible roles and playbooks.
- cookscodeinc.utils.dns_inventory_gen - Generate Ansible inventory from DNS zone files.
- cookscodeinc.utils.fetch_tags_module - Fetch tags from GitHub or GitLab APIs.
- cookscodeinc.utils.parse_tags_module - Parse version tags into structured components.
