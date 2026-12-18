"""Plan B4 (plans/docs_and_first_answer.md): a block diagram per curated example, drawn from its Python.

docs/examples/diagrams.yaml names what each page draws; waveflow.viz.gallery draws them.  Redraw with
``python -m waveflow.viz.gallery docs/examples/diagrams.yaml`` after changing an example's structure or the
renderer."""

from __future__ import annotations

from pathlib import Path

import pytest

from waveflow.viz.gallery import load_spec, render_page, render_sketch
from waveflow.viz.render import _asset

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs" / "examples" / "diagrams.yaml"
SPEC_OBJ = load_spec(SPEC)
DRAWN = [e for e in SPEC_OBJ.entries if e.target]
SKETCHED = [e for e in SPEC_OBJ.entries if e.sketch]


@pytest.fixture(autouse=True)
def _repo_on_path(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.chdir(ROOT)


def test_every_curated_example_is_in_the_gallery_spec() -> None:
    curated = {p.parent.name for p in (ROOT / "docs" / "examples").glob("*/index.md")
               if "\nexample_dir:" in p.read_text(encoding="utf-8")}
    named = {e.page for e in SPEC_OBJ.entries}
    assert curated == named, f"missing: {sorted(curated - named)}; not curated: {sorted(named - curated)}"


@pytest.mark.parametrize("entry", DRAWN, ids=[e.page for e in DRAWN])
def test_the_diagram_is_current_draws_with_no_warning_and_is_linked(entry) -> None:
    page, warnings = render_page(SPEC_OBJ, entry)
    assert warnings == []
    dest = SPEC_OBJ.page_dir(entry) / "diagram.html"
    assert dest.exists() and dest.read_text(encoding="utf-8") == page, (
        f"{dest.relative_to(ROOT)} is stale: redraw the gallery (see this module's docstring)")
    pages = SPEC_OBJ.page_dir(entry).glob("*.md")      # the index, or the architecture page
    assert any("](diagram.html)" in md.read_text(encoding="utf-8") for md in pages), "no page links the diagram"


@pytest.mark.parametrize("entry", SKETCHED, ids=[e.page for e in SKETCHED])
def test_the_sketch_is_current_and_shares_the_layout_engine(entry) -> None:
    dest = SPEC_OBJ.page_dir(entry) / "sketch.html"
    assert dest.exists() and dest.read_text(encoding="utf-8") == render_sketch(SPEC_OBJ, entry), (
        f"{dest.relative_to(ROOT)} is stale: redraw the gallery (see this module's docstring)")
    assert f'<script src="{SPEC_OBJ.elk}"></script>' in dest.read_text(encoding="utf-8")


def test_pages_without_a_diagram_have_none_on_disk() -> None:
    stray = [e.page for e in SPEC_OBJ.entries if e.none and (SPEC_OBJ.page_dir(e) / "diagram.html").exists()]
    assert not stray


def test_the_pages_share_one_current_copy_of_the_layout_engine() -> None:
    elk = SPEC_OBJ.elk_dir / "elk.bundled.js"
    assert elk.read_text(encoding="utf-8") == _asset("elk.bundled.js")
    assert (SPEC_OBJ.elk_dir / "ELK_LICENSE.md").exists() and (SPEC_OBJ.elk_dir / "ELK_NOTICE.md").exists()
    for e in DRAWN:
        page_dir = SPEC_OBJ.page_dir(e)
        assert (page_dir / SPEC_OBJ.elk).resolve() == elk.resolve()
        html = (page_dir / "diagram.html").read_text(encoding="utf-8")
        assert f'<script src="{SPEC_OBJ.elk}"></script>' in html and len(html) < 400_000
