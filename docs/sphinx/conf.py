"""Sphinx documentation configuration."""

import json
import sys
import tomllib
from pathlib import Path

import yaml
from nutrimatic.build import clean_module_docstring, skip_dupes
from sphinx.application import Sphinx

# -- Path setup --------------------------------------------------------------

# Add the source directory to sys.path so Sphinx can find your package
docs_dir = Path(__file__).resolve().parent
source_dir = (
    docs_dir.parent.parent / "src"
    if docs_dir.parent.name == "docs"
    else docs_dir / "src"
)
sys.path.insert(0, str(source_dir))

# -- Project information -----------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#project-information

metadata = json.loads("{\"author\": \"Jared W. Cook\", \"current_year\": \"2026\", \"project_name\": \"utils\", \"publication_year\": \"2025\"}")  # fmt: skip
project = metadata["project_name"]
author = metadata["author"]
release = tomllib.loads(
    (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text()
)["project"]["version"]
copyright = (  # noqa: A001
    f'{metadata["publication_year"]}-{metadata["current_year"]}, {author}'
)

html_context = {"copyright": copyright}

# Main Sphinx Entry Point
root_doc = "api"

# -- General configuration ---------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#general-configuration

# Mock imports that aren't available in your environment
autodoc_mock_imports: list[str] = []

extensions = [
    "myst_parser",  # MyST for Markdown
    "sphinx.ext.autodoc",  # autodoc for docstrings
    "sphinx.ext.napoleon",  # Supports Google/NumPy style docstrings
    "sphinx.ext.viewcode",  # Adds links to source code
    "sphinx.ext.autosummary",
    "sphinx_autodoc_typehints",
    "sphinx_markdown_builder",
]

myst_enable_extensions = [
    "colon_fence",
    "deflist",
]

smartquotes = False
numpydoc_class_members_toctree = False
autosummary_generate = True
autodoc_member_order = "bysource"
autosummary_generate_dir = "_autosummary_generated"

# Source file suffixes: support both .rst and .md
source_suffix = {
    ".rst": "restructuredtext",
    ".md": "markdown",
}

# Templates and exclusions
templates_path = ["_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]

# -- Options for HTML output -------------------------------------------------
# https://www.sphinx-doc.org/en/master/usage/configuration.html#options-for-html-output

html_theme = "sphinx_rtd_theme"
html_static_path = ["_static"] if (docs_dir / "_static").is_dir() else []

# Optional: show class members by default in the sidebar
autodoc_default_options = {
    "members": True,
    "undoc-members": True,
    "show-inheritance": True,
}


def add_markdown_front_matter(app: Sphinx, exception: Exception | None) -> None:
    """Add Jekyll metadata to generated Markdown, not to the input RST."""
    if exception is not None or app.builder.name != "markdown":
        return
    output_dir = Path(app.outdir)
    for path in sorted(output_dir.rglob("*.md")):
        if not path.is_file() or path.is_symlink():
            continue
        content = path.read_text(encoding="utf-8")
        if content.startswith("---\n"):
            continue
        relative = path.relative_to(output_dir)
        depth = len(relative.parents)
        front_matter = {
            "title": relative.stem,
            "layout": "default",
            "nav_order": depth,
            "parent": project if depth == 1 else relative.parent.name,
        }
        serialized = yaml.safe_dump(front_matter, sort_keys=False, allow_unicode=True)
        path.write_text(f"---\n{serialized}---\n\n{content}", encoding="utf-8")


def setup(app: Sphinx) -> None:
    app.connect("autodoc-skip-member", skip_dupes)
    app.connect("autodoc-process-docstring", clean_module_docstring)
    app.connect("build-finished", add_markdown_front_matter)
