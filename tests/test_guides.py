"""Tests for reading the bundled guides with `guides`, by a caller that is no
CLI command. `test_skills.py` covers what the CLI makes of them."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path

import pytest

from agent_discogs import guides
from agent_discogs.guides import (
    Guide,
    UnknownGuideError,
    guide_names,
    guide_path,
    list_guides,
    read_guide,
    read_reference,
    reference_names,
)
from tests.conftest import SKILLS

_CORE = ("a", "b")


@pytest.fixture
def tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Two guides of a caller's own: `core`, with two references, and `solo`,
    without front matter or references. What is no guide is left out."""
    core = tmp_path / "core"
    (core / "references").mkdir(parents=True)
    (core / "SKILL.md").write_text("description: Core é.\n", encoding="utf-8")
    for name in reversed(_CORE):
        (core / "references" / f"{name}.md").write_text(f"# {name}\n")
    (core / "references" / "data.json").write_text("{}")
    (tmp_path / "solo").mkdir()
    (tmp_path / "solo" / "SKILL.md").write_text("# Solo\n")
    (tmp_path / "empty").mkdir()
    (tmp_path / "README.md").write_text("no guide")
    monkeypatch.setattr(guides, "ROOT", tmp_path)
    return tmp_path


def test_the_installed_guides_are_read_as_shipped() -> None:
    assert guide_names() == list(SKILLS)
    for name in SKILLS:
        directory = Path(str(guide_path(name)))
        assert read_guide(name) == (directory / "SKILL.md").read_text(encoding="utf-8")
        for reference in reference_names(name):
            shipped = directory / "references" / f"{reference}.md"
            text = read_reference(name, reference)
            assert text == shipped.read_text(encoding="utf-8")
            assert text in read_guide(name, full=True)


@pytest.mark.usefixtures("tree")
def test_lists_each_guide_with_the_version_it_describes() -> None:
    installed = importlib.metadata.version("agent-discogs")
    assert list_guides() == [
        Guide("core", "Core é.", installed),
        Guide("solo", "", installed),
    ]


@pytest.mark.usefixtures("tree")
def test_full_appends_the_references_in_order() -> None:
    assert reference_names("core") == list(_CORE)
    assert read_guide("core", full=True) == (
        "description: Core é.\n"
        "\n\n---\n\n<!-- references/a.md -->\n\n# a\n"
        "\n\n---\n\n<!-- references/b.md -->\n\n# b\n"
    )
    assert reference_names("solo") == []
    assert read_guide("solo", full=True) == "# Solo\n"


@pytest.mark.parametrize("name", ["nope", "", "empty", "../core", "core/references"])
def test_only_the_name_of_a_guide_is_taken(tree: Path, name: str) -> None:
    for read in (read_guide, guide_path, reference_names):
        with pytest.raises(UnknownGuideError) as caught:
            read(name)
        error = caught.value
        assert (error.name, error.reference) == (name, None)
        assert error.available == ("core", "solo")
    with pytest.raises(UnknownGuideError):
        read_guide(str(tree / "core"))


@pytest.mark.parametrize("reference", ["nope", "", "a.md", "data", "../SKILL"])
@pytest.mark.usefixtures("tree")
def test_only_the_name_of_a_guides_own_reference_is_taken(reference: str) -> None:
    with pytest.raises(UnknownGuideError) as caught:
        read_reference("core", reference)
    error = caught.value
    assert (error.name, error.reference, error.available) == ("core", reference, _CORE)
    assert str(error) == (f"unknown reference {reference!r} in guide 'core': use a, b")


def test_a_caller_reads_guides_of_its_own(tree: Path, tmp_path: Path) -> None:
    own = tmp_path / "elsewhere"
    (own / "mine" / "references").mkdir(parents=True)
    (own / "mine" / "SKILL.md").write_text("description: Mine.\n")
    (own / "mine" / "references" / "r.md").write_text("# R\n")
    assert tree != own
    assert [(g.name, g.description) for g in list_guides(own)] == [("mine", "Mine.")]
    assert reference_names("mine", own) == ["r"]
    assert read_guide("mine", root=own) == "description: Mine.\n"
    assert read_reference("mine", "r", own) == "# R\n"
    with pytest.raises(UnknownGuideError, match="use mine"):
        read_guide("core", root=own)
