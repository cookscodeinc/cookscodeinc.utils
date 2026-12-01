# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keep the role and published network design documentation in sync."""

import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROLE = ROOT / "roles/libvirt_network"
SITE = ROOT / "docs/jekyll"


def test_network_diagram_is_accessible_and_mirrored() -> None:
    diagram = ROLE / "docs/network-design.svg"
    assert (
        diagram.read_bytes()
        == (SITE / "assets/images/libvirt-network-design.svg").read_bytes()
    )
    root = ET.parse(diagram).getroot()
    ns = {"svg": "http://www.w3.org/2000/svg"}
    assert root.find("svg:title", ns) is not None
    assert root.find("svg:desc", ns) is not None
    assert root.find(".//svg:script", ns) is None
    readme = (ROLE / "README.md").read_text()
    assert "(docs/network-design.svg)" in readme
    assert "(docs/network-design.md)" in readme


def test_network_guide_is_mirrored() -> None:
    source = (ROLE / "docs/network-design.md").read_text()
    site = (SITE / "_manual/tutorials/libvirt-network.md").read_text()
    expected = source.replace(
        "](network-design.svg)",
        "]({{ '/assets/images/libvirt-network-design.svg' | relative_url }})",
    )
    assert site.split("---\n", 2)[2].lstrip("\n") == expected
    assert (
        "{% link _manual/tutorials/libvirt-network.md %}"
        in (SITE / "_manual/tutorials/index.md").read_text()
    )
